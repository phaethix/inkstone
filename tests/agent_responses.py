"""Scripted shot calls for the existing single-panel director-loop fixtures."""


def shot_response(tool, person, *, panel_id="p1", sentence=1, stage="adult", timeline="present"):
    if tool == "locate_shots":
        row = {
            "first": sentence,
            "last": sentence,
            "timeline": timeline,
            "binding": {"subjects": [{"name": person}]},
        }
    elif tool == "stage_shots":
        life = [dict(at=sentence, timeline=timeline, period="depicted", age=None)]
        row = {"people": [{"name": person, "seen": sentence, "stage": stage, "life": life}]}
    elif tool == "describe_shots":
        row = {"facts": []}
    elif tool == "inspect_panel":
        return {
            "cast_supported": True,
            "action_matches": True,
            "people_match": True,
            "observations_match": True,
            "defects": [],
            "readable_text": [],
        }
    else:
        raise AssertionError(f"unexpected tool {tool}")
    return {"shots": [{"panel_id": panel_id, **row}]}
