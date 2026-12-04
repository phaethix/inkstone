# Image prompts stay positive

The Agnes image queues drop `negative_prompt`, and the text encoder paints nouns it reads, including a ban, an audit quote, or a word such as dialogue or chrome. Every model-facing image string therefore goes through `finalize_image_prompt`, which keeps drawable clauses and appends positive locks. A prohibition in the positive prompt is not a substitute.
