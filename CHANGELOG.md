# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed
- **Action prose keeps character tags and intact clauses, unnamed companions
  named in the grounded action pass prompt and review, teens get an explicit
  age cue, and stray bed or peephole guards stay out of unrelated scenes.**
  CJK names are replaced with `person A` / `person B` before sanitizing, so
  the action never collapses to holes such as `of holding` or `'s face`, or
  to camera labels such as `medium shot; medium`. Unnamed classmates,
  students, and other companions written in the action may appear in the
  image and are not treated as extra cast. `stage: teen` carries an explicit
  13-15 visual age cue, and a shot that names a school apron keeps that
  garment. Leftover `not present` fragments are stripped, the empty-bed
  guard appears only in bed scenes, and solo-person guards mention a doorway
  or peephole only when the scene does.
- **Medium character shots keep faces and outfits, absent or unmentioned
  people leave `sd.people`, off-panel clauses stay out of the image prompt,
  authorized background workers pass review, and blank letter paper no
  longer asks for ink texture.** A `medium shot` or `wide shot` with a
  full-body action such as dragging a carpet is not rewritten as
  `hands only` just because the action names an `arm`. Dropped
  `person A` / `person B` subjects are restored. Explicit absence
  (`does not appear`, `不出镜`) and possessive place mentions
  (`person C's open doorway`) drop that person from `sd.people` and from
  the visual prompt. A solo close-up keeps only the people the action
  actually stages. `off-panel` / `画外` clauses are stripped from the
  image prompt while captions stay. Review accepts unnamed movers or
  workers when the action stages them. Blank letter close-ups emit one
  clean `plain blank unruled cream paper` constraint with no faint ink
  texture.
- **Scenery shots drop leftover cast, prompt and review share one depicted
  cast, solo close-up settings stay environmental, and hair is not stored as
  an outfit.** Empty-frame, no-people, and prop-only shots clear
  `resolved_cast`, `sd.people`, and `plan_chars` so the prompt never names a
  person and review never demands one. Unevidenced extras drop even when
  `person_evidence` is empty or only one person remains. The reviewer checks
  only the people the prompt actually names. A newspaper beat asks for
  abstract gray columns with no masthead on the first pass. A solo close-up
  setting keeps the hallway and drops an off-cast classmate's glare. Hair
  phrases such as `gray-white hair` are not kept as `outfit_lock`. Sign and
  blank-paper rewrites keep spaces, so prompts no longer glue
  `wordshanging` or leave `; of the page fills the frame`.
- **Prompt and review share one resolved hair/outfit, letter close-ups stop
  contradicting themselves, redraws keep stated props, and unevidenced extras
  drop.** The image prompt, reviewer, and inspector all read the same resolved
  per-panel hair, outfit, face, stage, and age after `stage_hair` is synced
  with `hair_lock`. Male early-1900s hair is not stored as `long` when the
  Chinese source says `长了一头` without `长发`/`长头发`. An `extreme_close`
  prop or hands shot asks for hands and the prop, not scenery-only, and review
  does not fail cast for a missing face when hands hold the prop. A written
  letter keeps abstract illegible ink, quoted `legible` lines are rewritten
  before drawing, and review never treats that page as a required blank
  surface. Redraw corrections keep every key prop named in `action` /
  `sd.action`, including a lit cigar. A planned extra with no
  `person_evidence` and no depiction in the action is dropped. Bible look
  sanitizing repairs leftover punctuation instead of leaving broken fragments
  such as `-to-` or `He is,`.
- **Grounded person-evidence cast stays in the shot, bereaved mothers stay
  adult, written letters keep illegible ink, and dangling bible placeholders
  are stripped.** A character with grounded `person_evidence` who is visibly
  depicted is promoted into `resolved_cast`, `sd.people`, and `plan_chars`.
  First-person `母亲` evidence binds to the narrator unless the beat names
  the narrator's own mother, in which case both stay and offscreen
  dialogue-only names are dropped. A bereaved-mother beat forces the narrator
  to `adult` on the present timeline, and an adult prompt never emits a girl
  or teen `face_lock`. Written-letter redraws keep abstract illegible ink
  instead of blank paper, review ignores bitten-nail and fifth-candle
  reflection minutiae when the core shot is present, and look locks such as
  `as above` / `同上` are treated as placeholders.
- **Grounded youth stages beat elderly face locks, servant aliases no longer
  inherit the letter-reader, clock-face numerals are not readable text, and
  child/promoted cast stay aligned with review.** A panel grounded `child`,
  `teen`, or `young_adult` keeps that stage and its matching outfit even when
  the base `face_lock` describes an elderly present-day look. An adult-grounded
  elderly servant keeps `stage: adult` in the prompt so it matches
  `resolved_cast`, while review still accepts apparent `adult` / `elder` /
  `elderly` at age 55–85. `作家仆人` is a servant alias, never the novelist, so
  `老约翰` does not inherit `writer` / `letter_reader` aliases or age 41.
  Station clock-dial numbers `1–12` and Roman `I–XII` are not fatal
  `readable_text` defects. A `narrative_function: child` person stays `child`
  unless the source states an adult age, and a classmate promoted into
  `resolved_cast` is added to the panel cast so review does not reject her as
  `extra_person`.
- **Placeholder look locks stay out of prompts and outfit review, elderly
  adult stages accept age 55–85, empty-cast scenery drops worker demands and
  readable signs, and planned action beats keep their bible cast.** Reconcile
  strips sentinels such as `untouched, no explicit source description` from
  `outfit_lock`, `hair_lock`, `face_lock`, and stage maps. Prompt assembly
  never emits those placeholders, and a missing or placeholder stated outfit
  is not treated as a visible-outfit contradiction, while era wardrobe bans
  still reject hoodies and sneakers. An adult-grounded elderly servant may
  inventory as adult or elder at apparent age 55–85, and the prompt keeps
  `stage: adult` aligned with `resolved_cast`. A scenery-only
  panel with an empty cast is not rejected for missing painters or workers,
  and a mentioned sign is rewritten as a blank unmarked wooden board. Panel
  grounding adds bible characters the planned action names by alias or unique
  kinship (`wife` / `妻子`, `mother` / `母亲`) when the source beat supports
  them, and `sd.action` stays on the planned beat instead of an earlier
  source sentence.
- **Kinship-possessive names stay distinct, planned cast survives dialogue
  mentions, and period outing jackets plus extreme-close letter shots keep
  their contracts.** `陌生女人` is never queued as an alias of
  `陌生女人的母亲` or `陌生女人的儿子`. A named servant absorbs a generic
  `"the servant"` extra. A planned narrator whose quill and face are in the
  action stays in `resolved_cast`, and action sanitization never collapses
  the clause to `medium shot;`. A boy whose bed is out of frame stays out of
  the cast. Early-1900s `light sport coat` / `运动服` rewrite to a period
  outing jacket and are not treated as modern athleisure. Extreme close-ups
  of a letter omit the full-body `outfit:` clause and neutralize a legible
  salutation into blank cream paper.
- **Narrator clones collapse to one person, alias pollution stops, and close-up
  framing follows the grounded action.** Same-role `letter_writer` /
  narrator-variant rows (`瘦小的女儿`, `十三岁的我`, `陌生女人`, `叙述者`)
  merge in the Visual Bible and never occupy two `resolved_cast` slots. A
  present-timeline grieving scene keeps one adult mother and stages a depicted
  child in bed as `child`. Bare pronouns and conflicting occupational nouns
  are never stored as aliases. An explicit extreme close-up or hidden face
  overrides a `medium` shot prefix. A past `@teen` / `@child` plan stage is
  kept, and a rewritten `"near it"` restores the named vase. A school-style
  top with a patched pinafore is not rejected against a stated school uniform.
- **Empty-of-people panels drop the planned cast, adult stages no longer inherit
  a co-present `@elder` or `@teen` look, and close-up framing stays on the named
  detail.** An `empty of people` / `no people present` corridor clears
  `resolved_cast` and never emits a person identity. A 41-year-old novelist
  stays `adult` beside `@elder`, and an adult mother stays `adult` beside
  `@teen`. An unmarked blank envelope keeps `blank` and does not ask for
  cursive ink; a singular-hand close-up is not rejected for a two-handed lift
  or a missing face. Wide room shots do not mix in tight `hands_only` crop
  rules. An extreme close-up of knuckles suppresses the full-person identity
  block. `the girl` / `the girl's` / `the teen girl` / `女孩` bind to the
  child or teen girl, never the mother.
- **Stale `@child` plan tags no longer outrank a resolved adult or teen stage,
  alias cast slots collapse before person tags, and co-present planned people
  stay in frame.** A grieving adult mother keeps `adult` even when the plan
  still says `@child`. A 13–15-year-old `女孩` planned `@child` and drawn
  `teen` is compatible. `Writer R` / `著名作家 R` and `old John` /
  `老约翰（仆人）` / `butler` dedupe to one person each, and the novelist never
  inherits age 13. A planned mother or `R` depicted in the action stays in
  `resolved_cast`. Hands-only letter review ignores a missing jacket sleeve,
  drops a self-accepting defect note, keeps handwritten-page wording, and
  strips `mentioned in memory` from outfit locks. Chapter panel IDs stay
  unique across pages, and a pause summary cannot claim a page was fully
  drawn and accepted while any panel on that page is not KEEP.
- **Youth flashbacks keep teen/child stage, identity locks, and classmate
  isolation; timeline citations recover the planned cast.** A 13–15-year-old
  `女孩` is never staged `adult` beside `13–15 features`. Bible merge keeps a
  non-empty `identity_line`, an English `role`, and a `child` narrative
  function. `女同学` stays a separate classmate, never the adult narrator.
  Staging that fails only because `life` marks a different timeline, or
  because blocking is not a visible action, falls back to the panel's
  planned characters and action. `not yet visible` stays offscreen. A
  woman's inset hand is `adult` and hands-only. Eyes/face focus is not
  rewritten as `hands and prop only, no faces`. Possessive name stripping
  uses `person A's` / `person B's` and never leaves `the the`.
- **Hands-only crops ignore outfit and unknown-identity mismatches, and
  stationery panels keep decorative cursive.** A hands-only or
  hands-and-prop shot does not redraw for cuff/sleeve outfit notes or an
  `unknown` inventory when only hands are visible. Letter, envelope,
  manuscript, and stationery panels do not redraw for `wrong handwriting
  script`, a Chinese opening line drawn as Western cursive, or a
  readable-text complaint whose only content is illegible decorative
  strokes. Speech bubbles, captions, and legible words or digits such as
  `forty-one 10` still fail.
- **Date-reading actions do not print the number, and period vest or tie
  underlayers stay with a tailored jacket.** When a panel reads a date,
  number, or headline, the prompt scrubs the literal number and asks for
  blurred indistinct gray print with no legible numbers, digits, or words.
  A vest, waistcoat, tie, or cravat under a 1900s jacket and collared shirt
  is not an outfit contradiction.
- **Surrounding context does not pollute a present-scene cast.** A person
  who is neither in `panel.characters` nor visible in `panel.action` stays
  out of `shot_decision.people`. A past-timeline teen narrator is not
  injected into a present apartment or mail scene. `letter writer` does not
  inherit novelist labels.
- **`--pages N --full-chapter` keeps a panel floor and usable settings.**
  The planner asks for at least `3 * N` panels, targets `4 * N`, and
  retries once when a plan stops at the opening scene. Empty `()` and a
  bare verb such as `stands` fall back to the scene location.
- **Possessive and offscreen names stay out of the cast and the only-people
  lock.** `F.'s closed door` does not stage `F.`. An action that says a person
  is not visible, remains off-panel, or is behind a closed door drops that
  person from `shot_decision.people` / `resolved_cast`, and the prompt does
  not both list them and hide them.
- **Decorative unreadable cursive on a letter or envelope is stationery
  texture.** Review does not redraw for `readable text in unlettered art` or
  `wrong handwriting script` when the panel asks for those ink strokes.
  Speech bubbles, captions, door signs, and legible words still fail. Deathbed
  closed-eye, white-shirt, and four-candle constraints apply only when the
  planned action shows the vigil, not when a letter close-up quotes that
  paragraph.
- **`the old butler` / `butler` / `old servant` bind to the butler bible row,
  and movers already in the bible are staged as adults.** An old, elder,
  butler, or grey-haired look is `elder`, never `child`. A past panel whose
  action says `the girl` stages the narrator as `teen` or `child`.
- **Chinese outfit metadata is stored in English, and a youth flashback is
  not filed as `teen@present`.** `校服` becomes a dark period school dress and
  `单薄的衣裳` becomes a thin plain cotton shift. An adult present identity
  keeps youth stages on `past`.
- **Later chapters keep the established narrator and novelist, and first-person
  `我` binds to `陌生女人`.** Cast extraction never drops a previously locked
  protagonist. `年轻男作家` / `作家` / `年轻小说家` resolve to the canonical
  novelist row. A classmate is never used as the letter narrator.
- **A letter-page close-up keeps its planned visible action.** Quoted letter
  narration of another scene does not replace the present-frame shot, and the
  prompt does not mark scenery-only while also describing a person action.
- **Action-cast restore keeps only people visible in this panel.** Reported
  speech does not add a servant or undescribed guests. An elderly / 60s /
  white-gray hair description stages `elder`, not `adult`.
- **A two-person action keeps both people, and an empty bound cast is filled
  instead of skipped.** Out-of-moment blocking is repaired so the panel can
  draw.
- **Extreme close-up framing stays a detail crop, correction prompts keep the
  full action, and a reviewer's own observation can affirm the required
  action.**
- **Deathbed panels state closed eyes, a white shirt, and four corner candles
  in the T2I prompt.** Faint unreadable texture is not a blocking
  `readable_text` rejection; open eyes on a corpse still fail review.
- **Grounded `child`/`teen` stages stay young through the shot, and listed
  or action-staged people stay in the cast.** A present flashback whose
  source says `十三岁` keeps `stage: teen` and age 13 instead of falling
  back to the bible adult lock. Child/teen `face_lock` text drops adult
  age and `gaunt, pallid` cues. Panel `characters` and action-staged
  extras such as a servant, widow, mother, or older man stay in
  `shot_decision.people` / `resolved_cast`, so the only-people lock
  matches the frame. A mother's reaching hand at the door edge does not
  fail visible inventory.
- **Review ignores indistinct newspaper print, pose clauses in outfits,
  and extreme-wide wardrobe drift, and inspection defects coerce to
  strings.** When the prompt asked for indistinct gray print columns,
  those marks are not `readable_text`; speech bubbles and legible words
  still redraw. Outfit locks drop `lying in` / `sitting on` / `standing by`
  clauses. Extreme-wide shots reject wardrobe only when the garment or
  color blatantly mismatches. Dict-shaped `inspect_panel` defects no
  longer raise `ValidationError`.
- **Placeholder cast rows never enter the Visual Bible, and aliases stay on
  the canonical novelist or narrator.** `unnamed`, `unknown`, `addressee`,
  `narrator`, `person`, `character` and `figure` are dropped instead of
  persisted. `addressee` / `你` / `the man` resolve to `R.`, never
  `stage: child`. `陌生女人@十三岁` / `narrator` / `我` resolve to `陌生女人`
  at `teen`. A female teen never inherits a male trousers or suit fallback.
- **Period sport paraphrases become one concrete tweed jacket.** Chinese
  `运动服` and English `sport suit` / `dashing casual sport suit` rewrite to
  `tailored brown tweed wool jacket over a collared shirt and dark wool trousers`.
  Review treats a tailored tweed, wool, or period suit jacket as consistent
  with that lock.
- **Decorative letter cursive no longer blocks review, and settings stay on
  the current shot.** Python verdict logic ignores a cursive-only
  `readable_text` complaint when the prompt asked for unreadable ink strokes
  on handwritten stationery. Speech bubbles, door plaques, and legible words
  still redraw. Setting lines describe the current environment and do not
  inject another panel's `holds the letter and envelope` action.
- **CJK translation retries until the T2I prompt is English.** Partial or
  truncated translator output is retried once with a zero-Chinese instruction,
  leftover CJK is stripped, and full-width punctuation such as `（` `）` is
  normalized to ASCII.
- **Visual Bible identity fields stay English, and elderly servants keep aged
  faces.** `face_lock`, `hair_lock`, `outfit_lock`, stage looks and identity
  lines are translated or stripped before T2I, so parenthetical Chinese such as
  `(头发灰白)` never reaches the prompt. An `elder` stage or an elderly name/role
  such as `老约翰` / `old servant` always adds English facial cues: elderly,
  wrinkled, 60s-70s.
- **Decorative letter cursive and calendar shots no longer fight the reviewer.**
  Unreadable cursive ink strokes on handwritten stationery are expected paper
  texture, not `readable_text`. Calendar, clock, sign, plaque and date-block
  shots ask for abstract blank grids or tick marks with no readable numbers.
- **Possessive door labels are neutralized.** `R.'s door` / `R's door` become a
  neighbor's or closed wooden door, and hallway shots ask for a plain unmarked
  door with no nameplate.
- **A bare `observation_mismatch` no longer forces a redraw.** When cast, action
  and people checks pass and no concrete defect is named, the panel is kept. A
  genuine mismatch must name the field or subject.
- **Action-staged background extras are allowed.** When the grounded action
  names movers, servants, passersby, a crowd, workers or a moving cart, the
  prompt no longer says those figures are banned, and review does not treat
  them as unauthorized extras.
- **Chinese action and setting stay drawable English.** `_strip_raw_cjk` no
  longer deletes grounded Chinese blocking into empty punctuation. Prompt
  assembly prefers the panel's English visual action or setting, translates
  leftover CJK into concise English prose, strips residual Chinese and
  malformed `@stage` tags such as `person A@child`, and never replaces a
  non-empty English field with a punctuation-only string.
- **Blank-paper and handwritten-ink clauses are mutually exclusive.** Open
  letters, envelopes, and manuscript pages ask only for visible dark-ink
  cursive strokes; newspapers ask only for indistinct gray print columns;
  blank stationery asks only for unmarked paper; shots with no paper prop
  emit neither clause.
- **Staging-only cast gaps no longer deadlock.** A planned extra who is
  physically staged, such as a sleeping mother beside the girl, is bound
  with a brief background phrase or pruned when the beat does not need them
  in frame, so gap repair does not stall on `nothing changed`.
- **Visual bible, review, and plan hygiene.** A canonical row name is never
  kept as another row's alias, age stripping leaves ranges such as
  `13-to-18-year-old` intact, review `issues` coerce non-string items to
  strings, and `plan_pages` drops a degenerate default `panel` placeholder
  with empty cast and shot.
- **Present `@child` stays a child when the bible has no adult stage.** An
  explicit `@child`/`@teen` tag is not rewritten to `stage: adult` just because
  the panel timeline is present, a child-only row such as `写信女人的儿子` keeps
  its stage outfit in both the image prompt and review, and a planned
  `@13`/`@25` age is applied instead of a later-life lock.
- **Image prompts drop raw Chinese source clauses and unused blank-paper
  boilerplate.** Blocking, action, and setting lines keep the English visual
  paraphrase, person tags are not substituted inside Chinese source text, and
  `completely blank, unmarked paper` is emitted only when the shot actually
  shows paper or a document.
- **Novelist aliases resolve to one canonical bible row.** `作家`/`writer`
  deduplicates with `R`, a planned `作家@25` stays in `resolved_cast`, a past
  or `@25` identity drops `about 41 years old`, and spoken dialogue never
  places `indecipherable dark marks` near a mouth.
- **Unprofiled extras keep gender and youth cues.** A staged name such as
  `女同学` with no bible row is drawn as a teen girl, not a bare identity line.
- **Gap repair can finish a progressed staging failure.** A blocking quote that
  cites a valid sentence is snapped to that sentence's unquoted source, missing
  life rows for a staged owner are backfilled, a framed body-part close-up binds
  its owner, and one follow-up repair is allowed when the failure reason changes.
- **Past `@child`/`@teen` flashbacks keep their planned stage.** A past page does
  not silently become `timeline: present; stage: adult`, and review rejects an
  adult or elderly drawing for a planned child or teen.
- **Stage faces and shared-bible merges keep identity locks.** Clothing and
  mending clauses are dropped whole, and a later chapter cannot replace an
  established adult outfit or letter-writer role with a flashback school outfit
  or a recipient role.
- **Period sport paraphrases and handwritten letters stay drawable.** Chinese
  `运动服` and English sport-jacket rewrites become unambiguous historical
  tailoring, and an open handwritten letter asks for visible ink strokes rather
  than blank paper.
- **Visual Bible merges ignore possessive role mentions and incompatible people.**
  A role such as "the dead son of the narrator" is the son, not the narrator, so
  the heroine is no longer folded into the dead child. Shared-bible matching,
  alias absorption, and high-confidence merges also refuse a known male/female
  clash or an incompatible narrative function, which keeps a distinct named
  person such as Ferdinand off the widow's alias list.
- **Outfit fallbacks stay role-true and distinct.** Historical locks no longer
  stamp unrelated characters with the same brown-cardigan wardrobe. A missing
  source outfit uses a period garment for that person's role, a grounded
  `stage_outfits` value replaces a generic fallback, and two people in one bible
  do not share the same fallback lock.
- **Panel identity follows the panel, not a stale label.** A nearby first-person

  age in the source beat sets that panel's stage, a display label strips an age
  baked into a character's name, and a redraw note cannot re-inject an age or
  stage from another scene. Source-quote time still vetoes a Visual Bible lock,
  but a missing quote no longer discards the whole appearance; valid stage/time
  locks are used as the fallback. Pronoun aliases such as "他"/"她" are no
  longer merged into one person.
- **Review evidence is reviewable and partial shots are not over-constrained.**
  The reviewer's visible-people inventory and structured checks are stored on
  the panel; a failed review stays unreviewed instead of becoming a verdict, and
  a body-only shot can confirm identity without claiming an unseeable age. A
  style prohibition removes its contradictory action clause before drawing and
  review. Structure evidence now fails on rejected, redrawn-unreviewed or
  review-failed panels, and a redrawn panel must be reviewed before another
  image or export.
- **Missing tool calls pause instead of aborting the checkpoint.** An empty
  `tool_calls` list is now inspected: exactly one complete call to a known
  production tool (XML function block or JSON call object) is accepted, while a
  nameless parameter fragment or prose is not guessed. The director retries the
  decision once inside the chat budget, then pauses with
  `stop_reason: tool_call_missing`; a plain rerun continues without `--fresh`.
  `function=name` is accepted only when the remainder is a known tool.
- **Appearance follows the person, stage and timeline.** Per-stage face/hair/
  outfit data is used when the source provides it; a child/teen stage no longer
  receives a later-life face, a past/flashback identity drops present-frame age
  wording (`early 41s`, `in his early forties`, `about 41 years old`) without
  losing a genuine younger look, and a missing hair lock is left unstated rather
  than filled with an invented silver-temple default. Placeholder stage values
  such as `N/A` are ignored, and a child cue changes only the person it refers
  to, not another adult who shares a gender.
- **Review judges the panel's own time and each person's stage.** The review
  prompt and structured checks are general: no built-in 41, silver temples,
  mother/doorway figure, or dead son. A present-age check does not run on a
  past/flashback panel or a child/teen stage, and a child does not pass because
  a later-life face is visible.
- **Captions do not stop at a comma before the source clause ends.** A caption
  ending at a comma is extended to the rest of its source sentence, still as a
  contiguous source span with no invented words.
- **Panel prompts carry the bible's own era wardrobe ban.** An
  `era_forbidden_wardrobe` list from the current book is read from the
  checkpoint and included in the panel prompt; clothing the panel's own action
  states may stay, and no fixed sneaker/modern-wardrobe list is substituted.
- **Generated images prefer inline bytes.** The Agnes/OpenAI-compatible image
  providers request `response_format: b64_json` and use `b64_json` whenever the
  response includes it, even when a URL is also present. The URL downloader is
  only the fallback and still refuses non-public addresses; no SSRF check was
  weakened.
- **A provider 429 pauses instead of poisoning the checkpoint.** Exhausting
  transport retries with `last status 429` writes `status: paused` /
  `stop_reason: rate_limit` and keeps panels, plans and observations; a plain
  rerun of the same `--out` continues without `--fresh`. Other exceptions stay
  `error`.
- **ask_user may not stop on a false budget/panel premise.** Before pausing,
  the loop compares the question with the checkpoint: remaining image/chat/turn
  budgets, planned panels, undrawn panels, unreviewed panels and redraw flags.
  A question that calls p4_a/p5_b undrawn when they are drawn, or says a redraw
  is impossible while image calls remain, returns an observation with the real
  counts and the next production step instead of `awaiting_user`. Genuine
  alias/style/gate questions still pause.
- **Export runs lettering before it can finish an unlettered plan.** If any
  planned panel has caption/dialogue/sfx text and the pages are not lettered,
  ``export`` runs ``letter_pages`` first (no chat budget needed) and binds the
  lettered pages. If lettering cannot run, export is refused with an observation
  that says so; a plan with no lettering text still exports art-only. ``finish``
  refuses an unlettered plan and rewrites a summary that claims a budget or
  rate-limit stop while chats, turns and images remain and no current
  rate-limit stop is active.
- **A reconcile merge never deletes a person when the canonical name is
  missing.** If ``F. 著名的小说家 -> F.`` names a canonical form the cast never
  extracted, the alias character and bible row are renamed to ``F.`` instead of
  being removed. The alias stays on the surviving row, so plan names such as
  ``r·``, ``著名小说家r`` and ``F. 著名的小说家`` resolve to the novelist and a
  panel that shows him gets his identity block. The same path is used by
  ``resolve_alias`` and by automatic ``build_bible`` merges; unrelated cast
  members such as the stepfather stay separate.
- **A kept or low-confidence alias never becomes another person's alias.** Low
  confidence merges are no longer copied onto the canonical row, and
  ``resolve_alias``/keep prunes the name from the other row. ``bible_row`` no
  longer treats a short name as the literary protagonist unless it is an actual
  name or alias: ``old john``, ``约翰``, ``仆人``, ``母亲``, ``儿子``, ``她`` and
  ``他`` do not resolve to the novelist, while recorded ``R``/``F.`` aliases
  still do.
- **Panel prompts no longer repeat a character card against the panel.** The
  drawn prompt uses one identity block per character, lets the panel action and
  setting own scene/pose/clothing, and only suppresses letters when the panel
  does not depict writing. A redraw note cannot restore the card's scene.
  A child-stage panel drops the adult age/hashed outfit, and action-stated
  clothing (e.g. a mourning dress) is not replaced by a hashed wardrobe.
  Reconciled per-stage outfits/hair are copied into the bible row, so an adult
  panel uses the reconciled adult dress rather than the derived cardigan, and
  a child panel uses the reconciled child outfit.
- **A present-age keep needs visible silver temples, not a claim.** When about 41
  is locked, a keep note that merely says the age is consistent or that the
  hair description is respected is forced to redraw unless the note reports
  visible silver temples or the structured ``visible_silver_temples`` check is
  true. Entirely dark hair is a redraw; a full grey head or beard is not
  required. Flashbacks and child characters skip the check.
- **Stage belongs to each character.** A child cue for the girl no longer tags
  the adult writer or the grey-haired butler as ``stage: child``. The writer
  keeps his adult stage, John keeps elder, and 女写信人 stays child; @child/
  @teen applies only to that name. Review redraws when the adult writer is
  drawn as a boy.
- **Review rejects unplanned people and Latin cursive on a Chinese letter.**
  An extra person outside the named cast/action sets a redraw (structured
  ``extra_person`` or an extra/unplanned/third note). Western/Latin cursive on a
  Chinese letter is a redraw even without a readable English word
  (``latin_handwriting`` or a cursive note), while Chinese-style marks remain
  acceptable.
- **A postponed redraw is reviewed and completed before the turn limit.** When
  ``redraw_panel`` is refused because other planned panels are unreviewed, the
  tool reviews those panels first and then performs the redraw in the same
  turn. If the turn limit or budgets truly prevent it, the deterministic summary
  names the pending redraw instead of calling the panel accepted.
- **A pending redraw is not dropped by lettering, export or finish.** A panel
  already marked ``redraw_requested`` blocks ``letter_pages``, ``export`` and
  ``finish`` while it has a redraw left and an image call remains. Once the other
  panels are reviewed, the postponed second redraw is allowed. If images or the
  per-panel redraw limit are exhausted, finish may complete only with an explicit
  ``pending redraw`` note in the summary.
- **A remembered young hair lock is not the present-day novelist.** Chinese
  ``光泽年轻的头发``/``年轻的头发`` and ``glossy (youthful) hair`` are removed
  from a present-age identity and replaced with dark hair that has first silver
  strands at temples; a flashback keeps the younger description and the girl
  never gets the present lock.
- **English role mentions do not inherit the novelist's age.** ``novelist's``,
  ``for the novelist``, ``when the novelist thanks her`` and similar mentions
  are stripped before age/literary lookup, so 陌生女人, 约翰, 女同学 and 斐迪南
  keep their own ages. Possessive names also choose gender from the head noun:
  陌生女人的儿子 is male; 陌生女人的母亲 is female.
- **Negated review notes are not defects.** “No extra person”, “not Latin
  cursive” and “no missing” are ignored by the extra-person, Latin-cursive and
  missing-name checks; real extra people, Latin cursive and missing names still
  force a redraw. Entirely dark hair at about 41 still forces an age redraw.
- **Plan-time captions must be source spans.** A caption that is not copied from
  the source is replaced with a containing span or dropped; paraphrases are not
  stored in the plan.
- **Present-day identity drops boyish style and restores silver temples.** The
  style-guide sentence is stripped from the face lock, and present-age cleanup
  removes ``playful boyish charm``, ``boyish`` and ``shiny hair``. An age-locked
  literary row with no hair lock restores ``dark hair with first silver strands
  at temples``; a younger flashback does not get the present-day hair lock.
- **“the girl” does not add the classmate.** A child/ girl token that can refer
  to a listed female/child character no longer adds a known classmate; the
  action must name or explicitly stage another girl. p4c keeps the letter
  writer only.
- **Review forces a missing named character or a young-looking mother.** A note
  saying a named character is missing/not visible/replaced forces a redraw, as
  does a note saying the action's mother is drawn as a young girl; a note that
  calls the figure the mother does not make it valid. Structured
  ``missing_named``/``mother_young`` flags do the same.
- **A caption starting mid-phrase is expanded to its source clause.** A
  fragment such as “光温暖、柔和、深情，” becomes “那眼光温暖、柔和、深情，”;
  a shortened complete opening such as “这天清晨返回维也纳” may stay.
- **Review judges the panel spec and stated facts.** The review prompt includes
  the panel action/setting, the locked gender and the stated present-day age,
  and explicitly does not treat an unstated hair color as a contradiction. A
  visible gender/age contradiction forces a redraw even when the note names the
  character correctly. A redrawn panel is unreviewed again, and repeated redraws
  are refused while other planned panels are undrawn or await review.
- **The bible locks the source's present-day age.** A numeric age stated for
  the character in the present scene replaces a younger extracted card or
  remembered age (e.g. 41 over a 25-year-old flashback). Plan aliases are
  resolved before the age lookup, so a present-day panel naming ``r·`` still
  carries ``about 41``. A panel with ``timeline: past`` (or a child/teen stage)
  does not get the adult present age; "young" in a present-day action is
  removed in favour of the locked age, but an elderly servant elsewhere in the
  same action is preserved. Mid-to-late ranges, “youthful hair” and “playful
  youth” are removed for the present identity; a flashback keeps its younger
  wording. Review refuses to certify a present-age lock that was missing from
  the draw prompt, forces a redraw when the prompt still carries youthful
  wording, and does not accept an “adult face” note as proof of about 41.
  Possessive mentions are removed before matching:
  “作家的女邻居” and “作家的仆人” no longer inherit the novelist’s gender, age
  or literary role.
- **Narrative functions follow roles, not the letter genre.** The letter author
  is `letter_writer`, the recipient/novelist is `letter_reader` when stated,
  and `narrator`/`叙述者` no longer turns every character into the writer.
  “陌生女人的母亲” is `parent`, not the writer; “信件接收者” is
  `letter_reader`.
- **Unstated-hair review text cannot keep a redraw alive.** Hair-only issues and
  explicit non-defect sentences are dropped; remaining hair text cannot make
  the image model hide a character's head. Real contradictions still keep the
  redraw.
- **Lettering notes lose layout words, not captions.** A note such as
  “Caption top-left of the diagonal panel.” becomes “Caption top-left of the
  panel.”; the caption text is unchanged.
- **A ``function=`` tool prefix is accepted.** A provider call named
  ``function=read_chapter`` runs ``read_chapter``; an unknown prefixed name is
  still an unknown-tool error.
- **One planned panel is one scene.** Split/diagonal/splash style language is
  removed from the style guide and split action wording becomes “single scene”;
  the suffix asks for one continuous scene. Inset-shaped panels get a continuous
  single-scene instruction (no borders, gutters or sub-panels), and inset/layout
  wording such as “a small framed inset inside the letter page” or “Outside the
  inset, in the margin:” is removed without leaving “Outside the ,”. The cast
  boundary includes a known person named only by the action or setting (a
  background servant, the child in the deathbed) with their identity, or stops
  claiming the listed names are the only people. Redraw notes cannot remove a
  person the planned scene shows or replace action/reconciled clothing with the
  derived outfit lock. “The letter writer's face” is a person description, not
  a letter in the picture; only action/setting writing cues trigger the Chinese
  handwriting instruction.
- **The stage is decided from the person, not a possessive setting.** Curly
  and straight apostrophes are normalized, so “Child’s deathbed scene” and
  “Child's deathbed scene” do not tag the adult mother as a child. Chinese
  possessive stage phrases are handled too.
- **Captions and dialogue follow their text.** The composed caption bar uses
  the same text-fitted width as a dialogue bubble instead of 90% of the panel,
  stays inside the owning panel, and a short caption no longer leaves a nearly
  full-width empty bar. `LETTERING_VERSION` is bumped so resumed runs re-letter
  the old geometry.
- **Lettering is normalized to a source span or dropped.** Before drawing, a
  caption/dialogue line is matched against the source with only surrounding
  quotation marks and a final stop repaired. A paraphrase is replaced by the
  source sentence it came from when its opening uniquely identifies it, or
  dropped; the strict fidelity check is unchanged. Stored plan text and the
  drawn lettering agree, and the page-plan artifact is rewritten.
- **A Chinese letter close-up does not ask for English handwriting.** The image
  prompt asks for decorative, non-readable strokes and no English words or
  salutation, while keeping “no speech balloons, no captions”; the English
  salutation invented by the image model is not requested.
- Chapter CLI runs now write `agent_trace.jsonl`, `runs.jsonl`, `review/`,
  `cas/`, `index/`, panels/pages and the export beside the chapter checkpoint,
  not in the parent project directory. Resumed chapter checkpoints are pointed
  at that directory too; the parent keeps only `chapters/index.json`.
- The `awaiting_user` resume hint includes `--chapter N` for chapter runs.
- Director-executed alias resolutions record `actor: director` and are excluded
  from `human_intervention_count` / `intervention_density`; human Web alias
  decisions remain counted.
- Fixture README metric count updated to 19 (the fixture file itself remains
  schema 3, as recorded).

### Added
- **Per-action tool schemas for the director.** `core/agent/toolset.py` defines
  one closed schema per production action with only that action's arguments.
  Agnes and the OpenAI-compatible provider expose `chat_tool_call`, which returns
  the selected function name plus its parsed arguments; the chosen tool
  normalizes into the existing `Decision`/`execute` path, so budgets, gates,
  CAS, review and checkpoints are unchanged.
- **Role-limited worker tools.** A specialist worker is offered only its role's
  schemas plus the `report_done` control tool; the allowlist is still enforced
  after the response, so a disallowed call is an observation with no side effect.
- **Bounded structured turn history.** `AgentState.recent_turns` keeps the last
  8 turns (tool, accepted/rejected arguments, bounded observation, refusal flag,
  actor) and is included in `prompt_view()`. It is additive: schema 6 is not
  renumbered and older checkpoints load with an empty list.
- **Agentic retrieval controller.** `core/knowledge/agentic.py` runs bounded
  retrieve → judge sufficiency → reformulate/retrieve-again with a hard
  `--knowledge-rounds` cap, approved-doc filtering and per-round reasons in
  state/trace/review. Keyword remains the default.
- **Local/offline embeddings.** `INKSTONE_KNOWLEDGE_EMBEDDINGS=local` selects a
  deterministic lexical hashing backend for tests and no-network practice; the
  HTTP OpenAI-compatible backend remains explicit and optional.
- **Audited intervention events.** `core/comic/interventions.py` defines the
  closed vocabulary; `rebuild`, web `redraw`, `alias_resolve`,
  `review_confirm` and agent `ask_user` producers now write it. Eval adds
  honest `export_clearance` and `intervention_density`, and
  `human_intervention_count` consumes the events instead of dead rebuild rows.
- **MCP confirmed plan/draw.** `inkstone_agent_plan` and `_draw` reuse the
  director tools under confirm, budgets and the stop file; Skill documents the
  plan → draw → letter → gates → export → eval host episode.
- **Chapter-scoped checkpoints.** `inkstone agent --chapter N` writes
  `<out>/chapters/chapter_NNNN/agent_state.json` with a parent index; chapter
  resume/gates/budgets are per chapter. Combined binding is explicitly next.
- **Web Agent skeleton.** Local `/agent` page lists director runs, shows
  status/gates/trace and can answer a waiting director through
  `core.agent.operator.run_answer`; starting runs/streaming/export buttons wait
  for the next tag.
- **Optional specialist workers (`--team`).** One supervisor can delegate a
  bounded task to a fixed screenwriter, painter, letterer or reviewer role. The
  worker uses the same `AgentState`, tools and budgets; it cannot ask the user,
  resolve an alias, export, finish or delegate again. Handoffs are recorded in
  `agent_state.json` (schema 4), `agent_trace.jsonl` (`handoff` / `worker_turn`)
  and the review manifest. Default stays single-director.
- **Optional embedding retrieval.** An explicitly configured OpenAI-compatible
  `/embeddings` endpoint can rank approved knowledge documents; vectors are
  cached by text digest and the director records retrieval rounds + provenance.
  Keyword retrieval remains the default and no endpoint/model/key is enabled
  implicitly. `inkstone knowledge backend` shows non-secret status.
- **MCP production operations and delivery proxies.** MCP adds read-only
  status/gates/roles, local structure evidence, and gated local letter/export
  (`confirm=true`), reusing `core/agent/operator.py`. Eval adds `handoff_completeness`,
  `gate_refusal_rate` and `human_intervention_count`; absent evidence stays
  `absent`.

### Changed
- **Invalid tool calls are recoverable.** An unknown tool or arguments that fail
  schema validation no longer set the director run to `status=error`; they are
  recorded as observations, traced with `refused: true`, checkpointed, and the
  next turn can choose a legal tool. Provider transport failures, chat-budget
  stops, the operator stop file and the deadline keep their stop behavior.
- **Legacy `decide` fallback.** A provider that cannot report the selected
  function name keeps the single forced `decide` tool; `chat_function_call`
  still returns only the parsed arguments dict.
- Demo and README now state that the committed offline fixture was recorded with
  a **scripted chat provider and a fake image provider**. It exercises the loop,
  budgets, gates, CAS/review and eval plumbing; it is not evidence of live model
  choices or real multimodal generation. The live path remains the only one that
  calls the model.
- `pyproject.toml` package description and keywords now use the
  comic-production Agent positioning.
- The offline `inspect` / `gates` demo path runs in the Eval workflow, with no
  API key and no network model calls.

## [0.2.0] - 2026-12-08

### Added
- **The Agent is the product spine.** `inkstone agent` is documented and
  positioned as the primary control surface; `inkstone generate` is the batch
  shortcut over the same stages. A director run now writes the same evidence as
  the batch path: every drawn panel, composed page and export is a content-
  addressed object with an `index/` manifest, and `review/` carries the
  manifest, exact prompts, plans, structure evidence, decisions, budgets,
  gates, model snapshot, and knowledge provenance digest. `tests/test_agent_artifacts.py`
  holds the parity contract.
- **Eval as a release gate.** New metrics `export_gate_clear`,
  `artifact_cas_coverage`, `review_packet`, and `knowledge_provenance`.
  `inkstone eval --strict` runs in CI on a committed fixture, and
  `tests/fixtures/agent_gate_blocked` asserts that a run exporting under an
  unresolved human gate fails.
- **Memory lifecycle.** Knowledge documents carry `draft` / `approved` /
  `expired`, `reviewed_by`, `reviewed_at`, `expires_at`, and `supersedes`;
  `inkstone knowledge approve|expire|audit` writes an append-only
  `audit.jsonl`, and retrieval sees approved, unexpired documents by default.
  Lessons gain `approved_by`, `expires_at`, a retire reason, and `lesson audit`.
- **Reproducible demo.** `examples/agent_demo.sh` and `docs/guides/agent-demo.md`
  show the live and offline paths; `docs/guides/agent-production.md` is the
  architecture, tool, budget, gate, and eval guide.
- **Panel-compose reliability (#96–#103).** Evidence quotes no longer reach
  portrait prompts; retry/rebuild release page skips; a completed panel chunk
  is recomposed when the plan, panel bytes, font, size, layout or prompt
  changed (`LETTERING_VERSION` bumped); a rejected panel size falls back to
  `1024x1024` once without a second charge; progress counts the page plan's
  panels; the web grid sorts by page; `--fresh` refuses a symlinked `--out`.
- **Agent practice surfaces over the comic product.** `inkstone agent` now runs
  pipeline-shared production stages — Visual Bible reconcile (`build_bible`),
  deferred lettering (`letter_pages`), an alias review gate (`resolve_alias`), a
  structural self-check (`check_structure`), and scene-knowledge retrieval
  (`retrieve_knowledge`) — on top of the previous read/plan/draw/review/redraw/
  export loop. The loop owns the budget and stop policy (`--chat-budget`,
  `--deadline-minutes`, `--stop-file`, existing `--image-budget` / `--max-turns`),
  the review/completeness/alias export gates (`--require-review`,
  `--min-review-coverage`), an atomic `agent_state.json` schema 3, an append-only
  `agent_trace.jsonl`, a `runs.jsonl` stop record, and `inkstone agent --status`.
- **`core/knowledge/` + `docs/knowledge/` + `inkstone knowledge`.** Authored
  comic-scene documents (style, cast bible, craft) retrieved by keyword and
  injected into the page plan through the new harness `{{scene_notes}}` slot.
  Embeddings are an explicit optional seam, not a default, and the corpus is
  separate from the human-approved craft lessons.
- **`core/eval/` + `inkstone eval`.** Comic-native metrics over a run's own
  artifacts: panel completion, review coverage, model redraw rate, lettering
  span fidelity, completion under budget, structure evidence, trace
  completeness; plus project-run metrics from `state.json` / `runs.jsonl` /
  review packets. Absent evidence is reported absent, never pass. A new offline
  `.github/workflows/eval.yml` evaluates the committed fixture run.
- **`inkstone mcp` and `skills/inkstone-comic`.** An optional stdlib-only MCP
  stdio server exposes five existing commands as tools, and an Agent Skill
  package teaches a host agent the real comic workflow. Both are surfaces over
  the current tools, not a second product.
- **Harness `{{scene_notes}}` slot and an A/B candidate.** The page-plan stage
  gains a scene-knowledge slot next to `{{craft_notes}}`;
  `examples/harness_candidates/beat_coverage` is a validated candidate that adds
  a beat self-check pass for `inkstone experiment`.

### Upgrade notes — page-plan scene slot
- **The page-plan stage gained a `{{scene_notes}}` slot**, so the harness digest
  changes and the first run after upgrading re-plans each chat stage once. The
  slot renders empty unless `retrieve_knowledge` filled it, so a run without
  scene knowledge produces the same plan it did before this change. Projects
  that rely on the old cache can run `inkstone migrate --check` to see the
  billable re-plan before spending it.

### Changed
- **README/ROADMAP/ONBOARDING reposition the project around the Agent.** The
  `v0.1.0` release badge is removed: there is no Git tag or GitHub Release yet,
  and the status badge says unreleased until there is one. `v0.1.0` remains the
  `pyproject.toml` package version.

### Security
- The Web UI no longer treats a matching `Host` and `Origin` as proof of
  same-origin. A loopback bind accepts only loopback names, and `/files/`
  no longer serves `source.txt`, checkpoints, or `review/`. Listening beyond
  loopback now requires `INKSTONE_UI_ALLOW_LAN=1`, `INKSTONE_UI_TOKEN`, and
  `INKSTONE_UI_ORIGIN`.
- Provider image downloads refuse non-https URLs, private and link-local
  addresses, and redirects onto those addresses.
- `scripts/start.sh` parses `.env` as `KEY=value` lines and does not `source` it.
- `INKSTONE_UI_HOST`, `INKSTONE_UI_PORT`, `INKSTONE_UI_MAX_BODY_BYTES`, and
  `INKSTONE_EXPERIMENTS_DIR` in `.env` are applied before the UI binds.

### Upgrade notes — prompt-harness identity
- **A prompt edit now invalidates the chat stage it belongs to.** Every chat
  stage's action key carries a digest of the request's stable identity: the
  system prompt, stage instructions, tool schema, model, and the stage's declared
  inputs. Editing `core/harness/data/common/system.md`, a tool schema, or a
  prompt builder now misses the old key instead of silently reusing the stored
  plan. Request digests use schema 3; render/letter/export keys stay on schema 2
  and do not move.
- **Accumulated context is pinned out of the digest.** The bible key still
  excludes the character table and bible prose; the page-plan key still excludes
  the recent-layout strings and the bible body. Those are accumulated context,
  and folding them in would cascade one edit through every later chunk. A genre
  or project-style change therefore does not re-reconcile the whole book.
- **The first run after upgrading re-plans each chat stage once.** Pages repaint
  only when the new plan's bytes differ from the stored plan, because the render
  key does not include the upstream plan key. Run `inkstone migrate --check` to
  see what a re-run would redo before spending anything: it reports billable
  chat calls, local-only redos, and how many pages stay reusable. Use `--budget`
  on a long book, and delete `cache.json` only if you intend to re-plan every
  stage.

### Added
- `inkstone verify` also reports the finished-page projection. "This page is
  done" is stored as `pages_done`, as `generated.pages`, and as a `render.page`
  manifest; the first two live in one document and are written together, so a
  disagreement between them is provable without re-deriving a key. The check
  fails on a page that is done without an artifact (or the reverse), a duplicate
  done entry, or a page that is both done and tombstoned/stale. A project that
  predates the projection reports `absent` instead of failing: `record_page_artifact`
  writes the artifact before the done entry in one document, so "every done page
  has no artifact" cannot come from a crash between two writes. The manifest is
  still not compared — it records inputs and outputs but not the page key, and
  re-deriving that key is the second derivation path the design forbids.
- The work graph moved to `core/pipelines/plan_graph.py` (`_build_plan_graph`,
  `_expand_page_render_nodes`, `_expand_panel_render_nodes`,
  `_append_page_render_nodes`, `_append_panel_render_nodes`,
  `_previous_render_node_id`, plus the two-line panel key helper).
  `creative_comic.py` is 3,037 lines. These are pure bookkeeping over the
  checkpoint — no provider, no key, no fingerprint — and they were 227 lines of
  the orchestrator that only needed `ProjectState` and the node types. Nothing
  here derives an action key: the graph says which node to visit, and the key is
  derived at the point of work, so this module cannot drift from `core.comic.cas`.
  The pipeline re-exports every name, so `tests/test_render_node_expansion.py`
  keeps patching them where it always did.
- Progress accounting moved to `core/pipelines/progress.py`
  (`panel_progress_counts`, `page_progress_counts`, `estimate_progress`).
  `creative_comic.py` is 2,961 lines. Progress is derived, never stored, and
  nothing here enters a key, so the number can change without invalidating work.
  The fallback denominator now reads `PANELS_PER_CHUNK_B` from `core.density`
  instead of restating `8`, so the default tier and the progress bar cannot drift
  apart. The pipeline re-exports all three names for `web/server.py` and
  `tests/test_estimate_progress.py`.
- Migration cost forecast: `inkstone migrate --check` reports what a re-run
  would redo without calling any provider. It compares each manifest's recorded
  `stage_src` against the hash current code computes, so a prompt or stage-code
  edit shows up as a provable miss rather than a guess. Billable chat calls,
  local-only redos, and reusable versus repaintable pages are reported
  separately, because a chat re-plan does not force a repaint unless the plan
  bytes change. `--json` gives automation the same numbers.
- Declared read edges: `core/pipelines/stage_registry.py` now names which stage
  produces each stage's hard inputs, and the pipeline rejects a registry whose
  edges are missing, name an unknown producer, or point at a later phase. This
  makes §5's declared-dependency rule machine-checkable instead of prose.
- Manifest stage validation: `verify` and `migrate` now reject a manifest
  whose `stage` is outside the declarative stage catalog. `migrate --json`
  gives automation a machine-readable upgrade report.
- Manifest migration: `inkstone migrate --out <dir>` reports and
  `--apply` rewrites legacy/incomplete `index/*.json` manifests to the
  current schema. Malformed files and key/filename mismatches are reported
  and never rewritten.
- Stage catalog: `core/pipelines/stage_registry.py` declares every stage,
  its scheduler phase, contract, and manifest stage. `inkstone stages`
  prints it, and `creative_comic` validates the catalog before the first
  billable call.
- Content-addressed planning: beats, page_plan, storyboard, and page_script
  now write `ok` manifests beside their caches. A lost `cache.json` restores
  them from CAS/manifests instead of re-paying the chat call, so those stages
  join extract/bible/render/letter/export in the manifest-hit rule.
- L2 references: finished-page rendering now consults the ledger's
  authoritative reference path before the character's cached portrait path,
  matching the priority table in the content-addressed design.
- Web theme toggle: a persisted light/dark switch in the nav (localStorage,
  applied before first paint). The light theme adjusts surfaces, borders,
  badges, buttons, inputs, and the tab slider; dark remains the default.
- Web A/B diff markers: the compact comparison now marks corresponding
  pages with ◆ inside each candidate plan, so the summary and the page list
  agree.
- Web visual pass: animated hero gradient, focus-visible rings, custom
  scrollbars, softer card depth, hover feedback on experiment rows/cards,
  checked-page chips, a shimmering progress bar, a responsive tab bar on
  mobile, clickable/keyboard-accessible result panels, and left/right
  keyboard navigation for the showcase carousel. Reduced-motion users get
  the static layout.
- Web A/B and sequence views: candidate cards now carry a compact
  page-level diff (page count plus the first differing layout intents), and
  a sequence shows a round timeline (done / picked / awaiting pick) above
  the current round.
- Web continuity review: each pending character now expands into page chips
  with checkboxes, Select all/Clear, Confirm selected, and Confirm all.
  `POST /api/project/<id>/ledger/confirm` accepts an optional `pages` list,
  so the Web UI can confirm a subset without dropping the rest of the
  pending set.
- Web A/B and sequence actions report failures through a temporary toast
  instead of a blocking `alert`; the continuity panel uses the same visual
  language.
- One-release harness fallback: `INKSTONE_HARNESS=0` forces the builtin
  tree, ignores `INKSTONE_HARNESS_DIR` / `--harness-dir`, forces the `general`
  genre, and disables craft-lesson injection. `review/manifest.json` records
  `harness_fallback: true`. The image renderer and export keys are unchanged.
  Intended for comparing behavior while the harness data layer settles.
- Sequential recursion in the A/B tab: `/api/sequences` lists sequence
  directories, `/api/sequence/<id>` returns the current round plus its
  candidate plans/structure reports, and `/api/sequence/<id>/pick|advance`
  reuse the CLI selection and compose writers. The SPA lists sequences above
  standalone experiments, keeps labels hidden before a pick, and advances to
  the next round from the same page.
- Sequential recursion: `inkstone experiment sequence plan --book ...
  --candidate <dir> --rounds N --out <dir>` creates round 1 with the current
  checkpoint (`base` or `--base`) plus the candidate directories. After a
  normal `experiment pick`, `experiment sequence advance --run <dir>` composes
  the pick into `rounds/<n>/checkpoint` and plans the next round from that
  checkpoint plus the same candidates. `sequence status` reports progress;
  the final advance marks the sequence `done`. Each round is a normal
  experiment packet, so the CLI, review files, and selection format are
  unchanged.
- Project-level harness override: `inkstone generate --harness-dir <tree>`
  or `INKSTONE_HARNESS_DIR` runs all six chat stages with a validated tree
  (extract, beats, bible, storyboard, page_plan, page_script). The tree is
  checked before the first billable call, its digest is recorded in
  `review/manifest.json`, and page-plan keys use its request digest. The
  image renderer and export keys are unchanged. `inkstone prompt
  --harness-dir` now applies to every stage, not only page_plan.
- Candidate-level A/B planning: by default each candidate now runs
  `extract`, `key_beats`, and `page_plan` under its own harness, so the probe
  compares the whole planning path. `--shared-evidence` keeps the cheaper
  page_plan-only probe (4 chat calls for base + one candidate instead of 6).
- `inkstone experiment compose --run <dir> --choice A --out <harness-dir>`
  materialises the picked candidate; `--merge-from B --component
  stage.page_plan` takes named components from another candidate. The tree is
  copied to staging, merged explicitly, validated with `Harness.validate()`,
  and only then moved into place. It writes `compose.json` + `ADOPTION.md`,
  marks the experiment `composed`, and never overwrites the builtin tree or
  an existing output directory.
- Web A/B card: the local UI lists experiments under
  `INKSTONE_EXPERIMENTS_DIR` (default `comic_out/experiments`), shows both
  anonymised plans plus their structure reports, keeps candidate labels hidden,
  and records a pick with a required `why` through
  `POST /api/experiment/<id>/pick`. The same `selection.json` writer is used by
  the CLI. After a pick, the card also composes the chosen tree into
  `<experiment>/adopted/` through `POST /api/experiment/<id>/compose`, with an
  optional `stage.page_plan` merge from the other candidate; the output path is
  fixed by the server, never chosen by the browser. `GET /api/experiments` and
  `GET /api/experiment/<id>` back the page.
- Planning-only blind A/B: `inkstone experiment plan --book ... --candidate base
  --candidate <harness-dir> ...` runs extract + beats once, then only the
  page-plan request under each candidate (no image calls), anonymises the
  candidates A/B/C, and writes `experiment.json`, per-candidate `prompt.json` /
  `plan.json` / `structure_report.json`. `inkstone experiment pick --run ...
  --choice A --why "..."` records the human choice in `selection.json` and
  reveals the label. The MVP probes page_plan only; extract/beats stay on the
  builtin harness, and it does not compose a harness automatically.
- External harness loading: `inkstone harness validate --dir <tree>`,
  `inkstone harness list --dir <tree>`, and
  `inkstone prompt --stage page_plan --harness-dir <tree>`. A tree is the same
  layout as `core/harness/data/`; it is validated before its first use.
- Lesson library MVP: `inkstone lesson add|list|retire` stores one
  human-approved craft note per file under
  `<INKSTONE_DATA_DIR>/library/<genre>/`, with a `cue`, `lesson`, evidence
  (run plus page/decision), confidence, and genre. `add` refuses a missing
  evidence run, a page decision without a page, a page that is not stale for a
  redraw, and any measurement marker; `--no-entry` records nothing. Page
  planning retrieves up to three active notes by genre plus cue-keyword overlap
  and injects them through the new `{{craft_notes}}` slot; the notes are pinned
  out of the page-plan key request so adding a lesson does not invalidate a
  book that was already planned. Disable injection with `INKSTONE_LESSONS=0`.
- The local `review/` packet now records the plan output under
  `plans/<stage>.c<chunk>.json` and a `pages.json` index, so a lesson can cite
  the page and the plan a human judged.
- `inkstone prompt --stage <extract|beats|bible|storyboard|page_plan|page_script>`
  prints the exact request a stage would send, including its digest; `--json`
  emits the full payload. This is the first way to review an effective prompt
  without spending a provider call.
- `inkstone harness validate|list` and the editable harness tree under
  `core/harness/data/`: the invariant system prompt now lives in
  `common/system.md`, the six `stages/*.md` user-message templates, and
  `genres/general.md` / `genres/wuxia.md` form the first domain pack.
  `render_stage()` substitutes named slots and fails on an unknown or missing
  slot. `INKSTONE_GENRE=wuxia` adds the domain notes to page planning and
  storyboarding; the default `general` adds nothing.
- A local `review/` evidence packet per run: `manifest.json`, `source.txt`,
  `prompts/<stage>.c<chunk>.json`, `structure_report.json`, and
  `decisions.jsonl`. It is written for humans and never enters a model prompt;
  disable it with `INKSTONE_REVIEW_PACKET=0`.
- A quality-verdict tripwire rejects a system prompt or tool schema carrying
  `structure_report`, `acceptance rate`, `quality score`, `redraw rate`, or
  `gate.json`. Source text is deliberately not scanned: a novel may legitimately
  contain those phrases.

### Changed
- `creative_comic`'s run inputs are now one `ComicRunOptions` dataclass instead
  of the same eighteen keyword parameters written into both the public function
  and its private body. The public keyword signature is unchanged, so every
  caller (CLI, Web, supervisor, probe, examples, tests) is untouched.
  `_creative_comic` takes one argument and unpacks it into the local names the
  body already used, so no stage code changed. The two functions that enter a
  `stage_source_hash` — `_portrait_key_material` and `_panel_key_material` —
  stayed in their module on purpose: `stage_source_hash` hashes
  `module.qualname` plus the source text, so relocating them would change the
  portrait and panel keys and repaint stored work.
- The export, layout, webtoon and CBZ stages moved out of
  `core/pipelines/creative_comic.py` into `core/pipelines/export_stages.py`
  (`creative_comic.py` 3,801 → 3,556 lines). The four stage-source constants
  moved with them and are re-exported from the pipeline module, because
  `core.comic.migrate._STAGE_SRC_CONSTANTS` reads them there by name; all twelve
  stage sources still resolve and no key changed. Tests that patched
  `ExportEngine` / `LayoutEngine` through the pipeline module now patch the class
  where it is defined (`core.comic.export` / `core.comic.layout`), which is the
  same object and no longer depends on which module happened to import it.
- Resume reconciliation moved to `core/pipelines/reconcile.py`
  (`is_within`, `soft_invalidate_render`, `is_unsupported_image_size_error`,
  `reconcile_state`), and `creative_comic.py` is 3,801 → 3,449 lines this
  release. It was the largest block in the pipeline that never issued a provider
  call, so extracting it costs nothing at runtime. The move also produced the
  first direct tests for it: `tests/test_reconcile.py` covers a missing panel
  file, a file outside the project, an orphan portrait, a page whose blank
  survives, and the no-change no-write case. One behaviour is now stated
  explicitly because it is easy to get wrong: a page that lost its lettered file
  keeps its projection entry and its blank but **loses** its `pages_done`
  record — the page is not finished, yet re-lettering it costs no image call.
- The skip/redo rule moved to `core/pipelines/resume.py`
  (`panel_needs_generation`, `page_needs_generation`, `drop_pages_outside_plan`,
  `scrub_chunk_lettering`, `stamp_action_key`), and `creative_comic.py` is
  3,384 lines. The same three-way branch was written out four times in the
  pipeline body and never tested in isolation; `tests/test_resume_rules.py`
  now pins the two rules that are easy to invert and expensive when wrong:
  a stale page is redrawn even though a projection record says it finished
  (otherwise an alias merge redraws nothing), and a content-policy skip is not
  retried (otherwise every resume re-spends quota on the same rejection).
- The lettering half of resume followed: `letter_key`, `letter_resume_status`,
  `plan_ready_to_letter` and `page_chunk_complete` now live beside the rules
  above, together with the three helpers they need (`plan_json`,
  `page_asset_path`, `known_character_names`). `creative_comic.py` is 3,261
  lines; `resume.py` is 255 and is now the whole "may this be skipped" module.
  The stage source is an **argument**, not an import: `_LETTER_STAGE_SRC` belongs
  to the pipeline, and reaching back for it would make the two modules import
  each other. The letter key is unchanged — the constant was restored verbatim
  and the functions it hashes never left `core.comic.*`.
  This move exposed one test that had silently depended on module placement:
  `test_a_changed_font_reletters_the_stored_blank` patched `h_env` on the
  pipeline module to simulate a font change, which stopped affecting the letter
  key once derivation moved. It now patches `core.pipelines.resume.h_env` too,
  and the test passes again — the behaviour never changed, only where the patch
  landed.

### Fixed
- **A newer `state.json` is no longer silently downgraded.** `state.json` now
  carries `schema_version` (currently 2). Files written before the field existed
  load as v1 and are stamped on the next save. A field this build does not know
  is logged at load and merged back at save instead of being deleted by the full
  dump that `extra="ignore"` used to cause — the failure mode was: open a newer
  project once with older code, and the next save removes the field for good. A
  file whose version is ahead of this build keeps the higher stamp, so a
  downgrade stays visible. Scope is top-level keys; a field nested inside a
  sub-model is still lost, which is what the version number is for.
- **UI writes no longer race a running pipeline.** `apply_review`,
  `apply_ledger_confirm`, and the state mutation inside `start_regen_job` take
  the same `<out>/.inkstone.lock` the pipeline holds. Previously they loaded an
  older checkpoint and saved the whole document, so a merge made while a job was
  running could be overwritten by that job's next save. A held lock answers 409
  instead of 500. The regen path releases the lock before starting the job,
  because the job acquires it for its own run.
- `migrate --check` no longer drops a manifest stage it cannot place. A
  registry stage missing from the forecast table was skipped entirely, and a
  known stage with no source hash fell through to "reusable"; both made the cost
  report cheaper for exactly the stage a developer had just changed. Unknown
  stages are listed in `unattributed` (CLI text and `--json`), and an
  unprovable stage counts as a miss.
- The four Web UI knobs (`INKSTONE_UI_HOST`, `INKSTONE_UI_PORT`,
  `INKSTONE_UI_MAX_BODY_BYTES`, `INKSTONE_JOB_TTL_SECONDS`) are read through
  `core.config`, so they join `ALL_ENV_VARS` and the `h_env` partition test. They
  are excluded from `h_env`: none of them can change a drawn byte.
- `core.comic.merge_cost_probe` imports `creative_comic` at call time. The
  module-level edge was a real cycle (`creative_comic` imports `core.comic.*`,
  and `stage_contract` imports a pipeline helper back), so `import core.comic`
  alone dragged in the whole pipeline.
- D-16: `h_env` is now scope-aware. Chat keys already used the request
  digest; the remaining letter/render/layout/webtoon/export scopes no longer
  share chat/image/font fields they do not read. Changing the chat model no
  longer invalidates image, letter, or export keys; changing the image model
  no longer invalidates letter/export keys; changing the font no longer
  invalidates render/export keys. This is a one-time recompute for the
  affected letter/render/export/layout keys, not for chat keys.
- D-18: `BudgetSpec.missing_stages` plus a pipeline startup check reject a
  spec that omits a stage the selected render mode will charge. An unfunded
  stage now raises a configuration error before any provider call instead
  of masquerading as budget exhaustion.
- D-11: `confirm_review(name, pages=...)` accepts a subset, and `inkstone
  identity --confirm NAME --page KEY` exposes it. `pending_pages` still
  reopens for every page when the reference version changes, but a human can
  now review a large cast in batches; the old confirmed state is backfilled
  from `reviewed_version` for pre-existing ledgers.
- D-20: `merge_character_alias` snapshots state and ledger and restores both
  if a later step fails, so a failed ledger rename can no longer leave
  `state.characters` and `consistency.json` disagreeing.
- State split: `source_units` and `adaptation_plans` are derived data and now
  travel in `cache.json` instead of `state.json`, removing the full-text
  rewrite from every projection-only save. Old inline states still load and
  split on the next full save.
- D-15: `tests/test_stage_contract.py` now locks the chat key argument
  surface, so a new key parameter (for example a character table) must be a
  deliberate contract change instead of a silent drift.
- D-13: the finished-page resume short-circuit no longer requires a visual
  bible. A completed chunk is complete from its page records, the same
  evidence the panel branch uses; a missing best-effort bible no longer
  forces a full no-op traversal before the next chunk.
- D-12: a new calendar day now advances `project.day` and clears the stored
  `paused_key` even without `--carry-over`; spent counts are reset only when
  carry-over is requested. A stale boundary can no longer suppress a new
  day's §6 stop record.
- D-14: `GateSession._hold` records a new boundary once per session, so a
  resume whose total chunk count or sample set changed reports the page it is
  actually paused at, while multiple beyond-sample pages in one run still
  produce a single stop.
- D-21: `clear_tombstones` now removes the released key from `pages_done`
  as well as `skipped_pages` and `stale_pages`. A page that was both done
  and stale could otherwise lose its retry marker while remaining marked
  done, making `rebuild --stage render --key` a silent no-op.
- D-20: `page_state_key` rejects negative or 10,000+ positions so the
  four-digit suffix invariant holds; `ensure_character_l1` no longer appends
  the same evidence/warning suffix on every call; recorded merge chains
  (A→B, B→C) resolve to the final canonical name; the dead panel-record loop
  is removed; and a concurrent merge whose kept name disappeared answers 400
  instead of leaking a `KeyError` as HTTP 500.
- D-08: `migrate_legacy_page_keys` now detects collisions instead of
  silently overwriting: a canonical positional key wins over a legacy alias,
  a discarded key is logged, `pages_done` / `stale_pages` / `skipped_pages`
  are deduplicated, and a duplicate `page_id` in a plan warns and keeps the
  first position.
- D-09: `ProjectState.load()` migrates legacy page keys itself, so the
  supervisor, `_run_structure`, the Web checkpoint fallback, GC, prune, and
  every CLI reader get positional keys without remembering to call the
  migration. The now-redundant explicit calls were removed.
- D-19: `INKSTONE_PDF_BATCH` moved into `core.config` as `ENV_PDF_BATCH` /
  `pdf_batch_size()`, so it is registered in `ALL_ENV_VARS` and visible to
  the registry test. It is excluded from `h_env`: it bounds peak memory and
  does not change output bytes. `core/comic/export.py` delegates to it.
- D-22: scheduler documentation corrected. The plan pass is graph-driven;
  render and export use the graph as a validation layer (assertions, export
  gate, outstanding check) while keeping deterministic sequential dispatch.
- D-17: `resolved_font_digest` caches by resolved path + `mtime_ns` + size,
  so a page no longer re-reads and SHA-256s a multi-megabyte CJK font 2–4
  times. A changed font file changes the key; `reset_caches()` clears it.
- D-23: all atomic writers now share `core/comic/atomic.py`: a new file gets
  the process umask (typically `0644`) instead of `mkstemp`'s `0600`, an
  existing file keeps its mode, the parent directory is fsynced after the
  rename, and a failed `os.fdopen` cannot leak the temp fd. This replaces the
  duplicate implementations in `state.json`, `cache.json`, budget, gate,
  ledger, and CAS.
- D-01: an alias merge can no longer leave `reviewed_version` ahead of
  `reference.version`, which silently disabled continuity review.
- D-02: `rebuild_from_state` clears the page set of a character that no longer
  appears on any planned page, and escalation ignores entries with no pages, so
  a rename cannot leave an unresolvable permanent pause. The entry's reference
  and reviewed version are retained.
- D-03: `load_or_rebuild` no longer swallows `OSError`; only a corrupt ledger
  (`ValidationError` / `JSONDecodeError`) falls back to a rebuild, and the fallback
  is logged.
- D-04: the sample gate's growth branch is clamped to at least one page, so a
  zero `chapter_pages` cannot make every page "beyond the sample" forever.
- D-05: `budget.json` and `gate.json` are read-modify-written under a
  data-directory lock, and an already-open session refreshes the shared spent /
  sample state before it writes. Two projects can no longer lose each other's
  charges or gate decisions.
- D-06: a corrupt shared `budget.json` or `gate.json` is quarantined as
  `<name>.corrupt-<timestamp>`, logged, and audited in `runs.jsonl`; the run
  rebuilds an empty account instead of failing every project. `OSError` still
  propagates, because a permission or I/O failure is not corruption.
- D-07: `GateSession.load` searches the shared data directory first and the
  project directory second, so the CLI and `gc` find a gate the pipeline wrote
  project-locally when no `data_dir` was supplied. `gc` already considers both.
- D-10: a cache-hit beats/page-plan stamp is saved at the mutation, not at the
  next end-of-run save. A budget/continuity pause or a crash can no longer lose
  the stamp and force the next resume to re-derive it.

### Upgrade notes
- **Upgrading recomputes each existing project once.** Stage keys are now
  content-addressed (extract, beats, page plan, bible, portrait, storyboard panel,
  finished-page render) and the legacy combined fingerprint is gone, so an existing
  project's next run recomputes the book under the new keys; recorded human decisions
  (review queue, dismissed aliases, merged aliases) survive. Treat the recompute as a
  batch job, not an incident: at the free tier's 1 RPM it costs roughly one minute per
  page of calls, so a 300-page book is on the order of five hours of wall clock.
  `--budget N` pauses the run when N calls are spent, and `--carry-over` re-arms the
  same budget on a later calendar day, so the recompute can settle over several days.
  Progress is counted in produced pages, not percentage: a resumed run first shows
  what was already produced and then advances.
- **`state.json` is now the small checkpoint; the heavy planning caches live in
  the sibling `cache.json`.** `chunk_cache`, `page_cache`, `beat_cache`, and
  `visual_bible` move there, and the first full save after upgrading splits the
  files. Readers using `ProjectState.load` / `ProjectState.save` are unaffected.
  Deleting `cache.json` recomputes the plan stages under their existing action
  keys (billable chat calls; already-rendered pages still restore from their
  manifests when the recomputed keys match). A corrupt `cache.json` raises
  until it is deleted — deliberately, so a lost cache never silently re-plans
  the book.

### Added
- Continuity-review escalation (§12 invariant 11 — the phase 5b follow-up): when
  one character's pending pages exceed `LEDGER_ESCALATION_THRESHOLD` (30, the same
  order as the sample gate), the run holds the render phase at the plan→render
  boundary — one deduplicated `stop` record per unchanged boundary — until a
  human confirms the affected pages as they are; at or below the threshold the
  flag stays quiet and only the ledger and the panel carry it. Confirming clears
  the pending set via `ConsistencyLedger.confirm_review`,
  `POST /api/project/<id>/ledger/confirm`, or
  `inkstone identity --out <dir> --confirm <name>`. The web UI now renders a
  "Continuity review" panel aggregating pending pages per character.
- M2 comic-specific pipeline: `creative_comic` orchestration (segment → extract → character
  consistency L1/L2/L3 → storyboard → generate → layout → export) with resumable `state.json`
  and content-safety graceful skip on upstream rejection.
- Chat provider abstraction (`ChatProvider` / `AgnesChatAPI`) with forced function calling.
- `core/comic`: `consistency` (L1/L2/L3), `segmentation`, `layout` (page + webtoon output),
  `export` (PDF via `manga2pdf` + pure-PIL webtoon PNG).
- `core/screenwriter` for structured extraction/storyboard planning with content-safety hygiene.
- End-to-end example (`examples/generate_comic.py` + `examples/scene1.txt`).
- M3 long-form + consistency hardening:
  - Cross-chapter character reuse: `CharacterAsset` persisted in `state.json`; `merge_characters`
    dedups by exact name so a portrait is never regenerated for a known character.
  - Alias detection: `detect_character_aliases` flags near-duplicate names (e.g. `方鸿渐` vs `鸿渐`)
    into `state.needs_review` for human review — no auto-merge, so a variant name is never silently
    forked into a second character that would fracture consistency.
  - Billing-free resume: per-chunk `extract`/`storyboard` cached in `ProjectState.chunk_cache`, so a
    resume reuses them and never re-pays the (billable) chat API; `panels_done` dedup avoids duplicate
    panel generation. `InsightFace` embedding / L4 iterative refinement remain deferred (GPU-only).

### Changed
- `state.json` no longer carries the heavy planning caches. `chunk_cache`,
  `page_cache`, `beat_cache`, and `visual_bible` are written to the sibling
  `cache.json`: a full save writes the cache file first and the checkpoint
  second, and the render loop's per-page and per-panel saves write the
  checkpoint only. Progress readers (web listing, resume seeding, timing) read
  the checkpoint without requiring the cache file. `ProjectState` fields,
  action keys, fingerprints, manifests, and output paths are unchanged.
- The render fingerprint no longer carries the manual identity, stage-lock,
  layout, voice-timeline, beats, or lettering tokens. The next resume of an
  existing project repaints its pages once, because the stored fingerprint no
  longer matches. A later lettering change still uses the letter action key and
  does not by itself repaint the blank. The structure fingerprint is the
  normalized source. The next resume of a project stored under the old pipeline
  version rebuilds its extract caches once and keeps the human alias decisions.
- Phase 3 extract, beats, page plan, bible, portrait, storyboard panel, and
  finished-page render use action keys. A matching key does not call the provider
  again. A page plan key omits the recent layout strings. A bible key omits the
  bible prose, so a recorded merge does not reconcile every chunk. A stale page
  still repaints. The alias-merge ceiling stays 15 image calls and 0 chat calls at
  300 pages, and the same 15 and 0 at 600 pages. A run plans every chunk before
  it draws a page or a panel. A page script key is that chunk's text, storyboard,
  and extracted elements. An empty stored key is stamped and does not call again.
  A beats key includes that chunk's extract key. A project that already stored a
  beats key replans those beats and its page plan once. A page plan key includes
  that beats key. A project that already stored a page plan key replans the
  pages once. Lettering that is not a contiguous span of the source is dropped.
  A trailing ellipsis stays only when the text before it is in the source. The
  stored blank is lettered again and the image provider is not called. The local
  Journey to the West excerpt now passes every structural check. The README and
  the contributor notes point at that excerpt. The page images and PDF stay in
  `comic_out/`. When that project is already stored, `scripts/run_showcase.sh`
  plans from its page counts and prints the structural check. A plan that
  uses those counts says so, and the tier constants stay the experience rate.
- Measured the cost of one typical alias merge at zero quota (§9 phase 0h, resolved item 26):
  on the fixed 300-page sample (20 chunks x 15 pages, alias on 5 pages of chunks 4/9/14) the
  re-run spends **15 image calls** (the 15 stale pages) and **0 chat calls**. The merge
  is recorded the way a human merge is, so the folded alias is not painted again and does
  not reconcile the bible on the re-run. That replaces the design's "15 to 190" / "15 to 20"
  estimates in the §9 threshold table. The same merge on 600 pages, alias still on those 15,
  spends the same 15 image calls and 0 chat calls, so the re-run does not grow with book length.
- **L3 face overlay is now OFF by default** (`INKSTONE_L3=1` to enable). The cv2/OpenCV
  face-swap pastes a close-up portrait face onto generated panels and deforms stylized faces
  whenever pose/angle/lighting differ (which is most of the time in comic art). Consistency now
  relies on the robust L1 (prompt hard-description) + L2 (reference img2img) path; L3 stays as an
opt-in experiment. `apply_l3` guards were also retuned to use absolute face-pixel size as the
  "big enough" gate instead of a fragile full-frame ratio.
- **Phase 0b: page identity is now positional** (`c{ci:04d}-p{idx:04d}`, matching panel keys).
  The model-generated `page_id` is retained for prompts and auditing but no longer participates in
  identity, so a replan that renames pages cannot orphan recorded pages. Existing
  `state.json` checkpoints with legacy `c{ci:04d}:{page_id}` keys are rewritten deterministically
  on load (zero quota, idempotent), so a resumed project is not repainted.

### Notes
- Executed the idempotency probe (§13 item 27, shipped by Phase 0h): two identical requests to
  Agnes (`agnes-image-2.5-flash`, 1024x1536) returned **different bytes** (1,441,715 and 1,336,638
  bytes; digests `6e53513f…` and `0d5c7e7d…`). The provider is not deterministic, so §8's
  duplicate-charge window stays open — "shrinkable, not closable" — now as a measurement rather
  than an assumption. Re-run with `scripts/probe_image_idempotency.py` (two image calls; the
  script loads `.env`).

## [0.1.0] - 2026-07-20

### Added
- `ImageProvider` abstraction layer: `AgnesImageAPI` (default) and
  `OpenAICompatProvider` (fallback), with a `get_image_provider()` factory.
- Token-bucket `RateLimiter` and an error collector that persists API failures
  to `logs/`.
- Project scaffolding: README, CONTRIBUTING, CODE_OF_CONDUCT, SECURITY,
  SUPPORT, CHANGELOG, issue/PR templates, CODEOWNERS, Dependabot, and a CI
  workflow (ruff lint + format check + pytest on Python 3.10–3.12).
- Upstream attribution and non-fork statement in `NOTICE`.
