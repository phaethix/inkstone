"""Agent artifacts: the same CAS + review-packet path as ``generate``.

A director run used to write only ``agent_state.json`` and
``agent_trace.jsonl``. That made it impossible to answer the questions a
review packet exists for: which prompt drew this panel, which bytes did the
export bind, and which human decisions were in force? This module closes that
gap without a second storage system:

- every drawn panel is stored as a content-addressed object with a manifest
  whose inputs are the prompt digest and (when present) the reference hashes;
- the composed pages and the export are stored the same way;
- ``review/`` gets the same layout as the fixed pipeline: ``manifest.json``,
  ``source.txt``, ``prompts/``, ``plans/``, ``structure_report.json``,
  ``pages.json`` and ``decisions.jsonl``.

The packet is local evidence for a human. It is never sent to a model.
Failures here are logged and never abort a run: generation that finished is
still generation, and the next resume rewrites the manifest.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from core.comic.cas import action_key, record_ok
from core.comic.env_snapshot import h_env
from core.config import ChatConfig, ImageConfig, genre, review_packet_enabled
from core.harness.spec import harness_digest

logger = logging.getLogger(__name__)

PANEL_STAGE = "agent.render_panel"
PAGE_STAGE = "agent.compose_page"
EXPORT_STAGE = "agent.export"
STAGE_SRC = "core.agent.tools"

REVIEW_DIR = "review"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _digest(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _read_json(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def model_snapshot() -> dict:
    """Provider/model names only. Keys never enter the packet."""
    chat = ChatConfig()
    image = ImageConfig()
    chat_model = (
        chat.agnes_chat_model if chat.provider == "agnes" else chat.openai_compat_chat_model
    )
    image_model = (
        image.agnes_i2i_model if image.provider == "agnes" else image.openai_compat_model_t2i
    )
    return {"chat": chat_model, "t2i": image_model, "i2i": image_model}


class AgentArtifacts:
    """Write one agent run's CAS objects and review packet. Safe to call twice."""

    def __init__(self, state, *, enabled: bool | None = None) -> None:
        self.state = state
        self.out_dir = Path(state.out_dir)
        self.root = self.out_dir / REVIEW_DIR
        self.enabled = review_packet_enabled() if enabled is None else bool(enabled)

    # -- manifest lifecycle ------------------------------------------------

    def start(self) -> None:
        if not self.enabled:
            return
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            (self.root / "source.txt").write_text(self.state.source_text, encoding="utf-8")
            manifest = _read_json(self.root / "manifest.json")
            manifest.update(
                {
                    "schema": 1,
                    "project_id": self.out_dir.name,
                    "status": "running",
                    "updated_at": _now_iso(),
                    "source_path": self.state.source_path,
                    "source_sha256": _digest(self.state.source_text)[len("sha256:") :],
                    "source_chars": len(self.state.source_text),
                    "genre": genre(),
                    "render_mode": "panel_compose",
                    "harness_digest": harness_digest(),
                    "model_snapshot": model_snapshot(),
                    "surface": "agent",
                }
            )
            if "started_at" not in manifest:
                manifest["started_at"] = self.state.started_at or _now_iso()
            manifest["agent_state"] = {
                "schema_version": self.state.schema_version,
                "image_budget": self.state.image_budget,
                "chat_budget": self.state.chat_budget,
                "max_turns": self.state.max_turns,
                "deadline_minutes": self.state.deadline_minutes,
                "stop_file": self.state.stop_file,
            }
            _write_json(self.root / "manifest.json", manifest)
            self.state.review_path = str(self.root / "manifest.json")
        except OSError as exc:
            logger.warning("agent review packet disabled: cannot write %s (%s)", self.root, exc)
            self.enabled = False

    def finish(self) -> None:
        """Write the closing evidence for a stopped, paused or completed run."""
        if not self.enabled:
            return
        try:
            manifest = _read_json(self.root / "manifest.json")
            manifest.update(
                {
                    "status": self.state.status,
                    "updated_at": _now_iso(),
                    "stop_reason": self.state.stop_reason,
                    "summary": self.state.summary,
                    "agent": {
                        "turns": self.state.turns,
                        "image_calls": self.state.image_calls,
                        "chat_calls": self.state.chat_calls,
                        "image_budget": self.state.image_budget,
                        "chat_budget": self.state.chat_budget,
                        "max_turns": self.state.max_turns,
                        "gates": self.state.gates.model_dump(),
                        "knowledge": self.knowledge_manifest(),
                        "team": {
                            "enabled": self.state.team_enabled,
                            "delegations": self.state.delegations,
                            "max_delegations": self.state.max_delegations,
                            "max_worker_turns": self.state.max_worker_turns,
                            "handoffs": [h.model_dump() for h in self.state.handoffs],
                        },
                        "cas": self.cas_manifest(),
                    },
                    "export_path": self.state.export_path,
                    "export_cas_key": self.state.export_cas_key,
                    "pages_done": (
                        [page.page_id for page in self.state.pages.pages]
                        if self.state.pages is not None
                        else []
                    ),
                }
            )
            if self.state.export_path:
                manifest["finished_at"] = _now_iso()
            structure = self._structure_payload()
            manifest["structure_ok"] = structure.get("ok")
            _write_json(self.root / "structure_report.json", structure)
            _write_json(self.root / "pages.json", self._pages_payload())
            self._write_decisions()
            _write_json(self.root / "manifest.json", manifest)
        except Exception as exc:  # noqa: BLE001 — evidence must never break a run
            logger.warning("agent review packet finish failed (%s)", exc)

    # -- artifacts ---------------------------------------------------------

    def record_panel(self, art, *, prompt: str, size: str, refs: list[str] | None = None) -> str:
        """Store one drawn panel and its manifest. Returns the action key."""
        path = Path(art.path)
        data = path.read_bytes()
        refs = list(refs or [])
        inputs = [
            _digest(prompt),
            *(_digest(Path(ref).read_bytes()) for ref in refs if Path(ref).is_file()),
        ]
        key = action_key(
            stage=PANEL_STAGE,
            stage_src=STAGE_SRC,
            inputs=inputs,
            params={"panel_id": art.panel_id, "size": size, "refs": len(refs)},
            env=h_env(text=prompt, resolved_size=size, scope="render"),
        )
        record_ok(
            self.out_dir,
            key=key,
            stage=PANEL_STAGE,
            stage_src=STAGE_SRC,
            env=h_env(text=prompt, resolved_size=size, scope="render"),
            inputs=inputs,
            name=path.name,
            data=data,
        )
        art.cas_key = key
        art.prompt_digest = _digest(prompt)
        self._record_prompt(art.panel_id, prompt=prompt, size=size, refs=refs, key=key)
        return key

    def record_page(self, path: Path, *, page_id: str) -> str:
        data = Path(path).read_bytes()
        key = action_key(
            stage=PAGE_STAGE,
            stage_src=STAGE_SRC,
            inputs=[_digest(data)],
            params={"page_id": page_id},
            env=h_env(text=page_id, resolved_size="", scope="render"),
        )
        record_ok(
            self.out_dir,
            key=key,
            stage=PAGE_STAGE,
            stage_src=STAGE_SRC,
            env=h_env(text=page_id, resolved_size="", scope="render"),
            inputs=[_digest(data)],
            name=Path(path).name,
            data=data,
        )
        return key

    def record_export(self, target: str, pages: list[Path], *, fmt: str) -> str:
        """Store the exported file; bind the page content ids as its inputs."""
        target_path = Path(target)
        if target_path.is_file():
            data = target_path.read_bytes()
            name = target_path.name
        elif target_path.is_dir():
            # PNG export is a directory: bind the ordered page bytes instead.
            data = b"".join(page.read_bytes() for page in pages)
            name = "pages"
        else:
            return ""
        inputs = [self._page_content_id(page) for page in pages]
        key = action_key(
            stage=EXPORT_STAGE,
            stage_src=STAGE_SRC,
            inputs=inputs,
            params={"format": fmt, "pages": len(pages)},
            env=h_env(text=str(target), resolved_size="", scope="export"),
        )
        record_ok(
            self.out_dir,
            key=key,
            stage=EXPORT_STAGE,
            stage_src=STAGE_SRC,
            env=h_env(text=str(target), resolved_size="", scope="export"),
            inputs=inputs,
            name=name,
            data=data,
        )
        self.state.export_cas_key = key
        return key

    def record_plan(self, stage: str, payload: dict) -> None:
        if not self.enabled:
            return
        try:
            _write_json(self.root / "plans" / f"{stage}.json", payload)
        except OSError as exc:
            logger.warning("agent review plan not written (%s)", exc)

    # -- internals ---------------------------------------------------------

    def _page_content_id(self, path: Path) -> str:
        try:
            return _digest(Path(path).read_bytes())
        except OSError:
            return ""

    def _record_prompt(
        self, panel_id: str, *, prompt: str, size: str, refs: list[str], key: str
    ) -> None:
        if not self.enabled:
            return
        try:
            safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in panel_id)
            _write_json(
                self.root / "prompts" / f"panel.{safe}.json",
                {
                    "stage": PANEL_STAGE,
                    "panel_id": panel_id,
                    "key": key,
                    "prompt": prompt,
                    "prompt_digest": _digest(prompt),
                    "size": size,
                    "reference_images": refs,
                },
            )
        except OSError as exc:
            logger.warning("agent review prompt not written (%s)", exc)

    def knowledge_manifest(self) -> dict:
        refs = self.state.knowledge_refs
        digest = hashlib.sha256()
        for ref in refs:
            digest.update(f"{ref.doc_id}:{ref.digest}".encode())
        return {
            "enabled": self.state.knowledge_enabled,
            "mode": self.state.knowledge_mode,
            "doc_ids": [ref.doc_id for ref in refs],
            "digest": "sha256:" + digest.hexdigest() if refs else "",
            "retrieval": sorted({ref.retrieval for ref in refs}),
            "rounds": [entry.model_dump() for entry in self.state.knowledge_rounds[-6:]],
        }

    def cas_manifest(self) -> dict:
        return {
            "panels": [art.cas_key for art in self.state.panels if art.cas_key],
            "export": self.state.export_cas_key,
            "objects": self._cas_object_count(),
        }

    def _cas_object_count(self) -> int:
        cas_dir = self.out_dir / "cas"
        if not cas_dir.is_dir():
            return 0
        return sum(1 for path in cas_dir.rglob("*.bin") if path.is_file())

    def _structure_payload(self) -> dict:
        if self.state.structure is None:
            return {
                "schema": 1,
                "source": "agent.check_structure",
                "ok": False,
                "checks": [],
                "absent": "check_structure has not run",
            }
        return {
            "schema": 1,
            "source": "agent.check_structure",
            "ok": self.state.structure.ok,
            "checked_at": self.state.structure.checked_at,
            "checks": [check.model_dump() for check in self.state.structure.checks],
        }

    def _pages_payload(self) -> dict:
        page_dir = self.out_dir / "agent_export"
        names = (
            sorted(path.name for path in page_dir.glob("page_*.png")) if page_dir.is_dir() else []
        )
        return {
            "count": len(names),
            "pages": names,
            "lettered": [
                entry.lettered_path for entry in self.state.lettering if entry.lettered_path
            ],
        }

    def _write_decisions(self) -> None:
        from core.agent.trace import read_trace

        rows: list[dict] = []
        for row in read_trace(self.out_dir):
            if row.get("kind") in {"answer", "stop"}:
                rows.append(row)
        runs = self.out_dir / "runs.jsonl"
        if runs.is_file():
            for line in runs.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict) and row.get("kind") in {
                    "gate",
                    "rebuild",
                    "export",
                    "user_accept",
                }:
                    rows.append(row)
        path = self.root / "decisions.jsonl"
        path.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
            encoding="utf-8",
        )
