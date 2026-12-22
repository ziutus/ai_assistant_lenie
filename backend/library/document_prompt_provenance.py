"""Producer labels for document fields and individual model-generated tags."""


def set_output_version(doc, task: str, label: str | None) -> None:
    versions = dict(getattr(doc, "chunk_prompt_versions", None) or {})
    if label:
        versions[task] = label
    else:
        versions.pop(task, None)
    if versions != (getattr(doc, "chunk_prompt_versions", None) or {}):
        doc.chunk_prompt_versions = versions or None


def add_tag_versions(doc, tags: dict[str, str]) -> None:
    if tags:
        versions = dict(getattr(doc, "chunk_prompt_versions", None) or {})
        versions["tagging"] = {**versions.get("tagging", {}), **tags}
        doc.chunk_prompt_versions = versions


def add_country_tag_versions(doc, audit: dict, added_slugs) -> None:
    label = audit.get("llm", {}).get("prompt_version")
    if label:
        added = set(added_slugs)
        add_tag_versions(doc, {
            f"kraj-{decision['slug']}": label for decision in audit["decisions"]
            if decision["slug"] in added and decision.get("prompt_version") == label
            and decision.get("llm_confirmed")
        })


def set_speaker_version(run, label: str | None) -> None:
    versions = dict(getattr(run, "prompt_versions", None) or {})
    if label:
        versions["speakers"] = [label]
    else:
        versions.pop("speakers", None)
    if versions != (getattr(run, "prompt_versions", None) or {}):
        run.prompt_versions = versions or None
