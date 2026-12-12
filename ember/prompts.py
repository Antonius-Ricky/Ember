"""The prompt library."""
import secrets

from .store import InputError


def new_library():
    return {"version": 1, "prompts": []}


def _find(library, prompt_id):
    for prompt in library["prompts"]:
        if prompt["id"] == prompt_id:
            return prompt
    raise InputError("That prompt no longer exists.")


def save(library, body, now):
    """Create a prompt, or replace the one whose ID is given."""
    title, text, tags = body.get("title"), body.get("body"), body.get("tags", [])
    if not isinstance(title, str) or not 0 < len(title.strip()) <= 200:
        raise InputError("Give the prompt a title of at most 200 characters.")
    if not isinstance(text, str) or not 0 < len(text.strip()) <= 15_000:
        raise InputError("The prompt must be 1 to 15,000 characters.")
    if (not isinstance(tags, list) or len(tags) > 10
            or not all(isinstance(t, str) and len(t) <= 30 for t in tags)):
        raise InputError("Use at most 10 tags of 30 characters.")
    if body.get("id"):
        prompt = _find(library, body["id"])
    else:
        if len(library["prompts"]) >= 1000:
            raise InputError("The library is full.")
        prompt = {"id": secrets.token_hex(6)}
        library["prompts"].append(prompt)
    prompt.update(title=title.strip(), body=text.strip(), updated_at=now,
                  tags=sorted({t.strip().lower() for t in tags if t.strip()}))
    return prompt


def delete(library, prompt_id):
    library["prompts"].remove(_find(library, prompt_id))
