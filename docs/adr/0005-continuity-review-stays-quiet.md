# Continuity review stays quiet

`consistency.json` is authoritative for which pages share a character reference. It is not derived from artifacts, and alias review (`needs_review`) does not answer that question. A reference change records pending pages and does not block the run. The run stops for a person only after one character's pending set passes the escalation threshold. Gate scores and acceptance language stay out of generative prompts (`FORBIDDEN_MARKERS`).
