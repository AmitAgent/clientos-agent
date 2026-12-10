# Prompts (3C)

One folder per prompt, one file per version: `<name>/v<N>.md`. Never edit a version an agent already uses;
add `v<N+1>.md` and change the pin in the agent. Format, variable rules and the API are in
`app/core/prompts.py`; the convention is also in `docs/ARCHITECTURE.md` ("Prompt registry").
