"""Brain health should only repair the Markdown links it reported."""
import pytest

from test_app import app, client  # noqa: F401 (fixtures)


@pytest.mark.parametrize(("opening", "indent", "fence"), [
    ("- ", "  ", "```"),
    ("* ", "  ", "~~~"),
    ("+ ", "  ", "````"),
    ("1. ", "   ", "~~~"),
    ("> 1) ", ">    ", "```"),
    ("- > > ", "  > > ", "~~~"),
])
def test_repair_skips_list_fence_and_resumes_after_it(opening, indent, fence):
    from hjernefnutt.vault import repair_link

    example = f"{opening}{fence}md\n{indent}[[missing]]\n{indent}{fence}\n\n"
    assert repair_link(example + "Fix [[missing]]", "missing", "new") == example + "Fix [[new]]"


def test_list_marker_in_fenced_code_is_not_a_closing_fence():
    from hjernefnutt.vault import repair_link

    example = "```md\n- ```\n  [[missing]]\n> ```\n[[missing]]\n```\n"
    assert repair_link(example + "[[missing]]", "missing", "new") == example + "[[new]]"


def test_broken_link_repair_leaves_code_and_other_paths_untouched(app, client):
    path = "docs/link-example.md"
    examples = (
        "Inline `[[old/place]]` and ``code with a ` and [[old/place]]``.\n"
        "Across `two lines\n[[old/place]]`.\n"
        "````markdown\n[[old/place]]\n```\n[[old/place]]\n````\n"
        "  ~~~text\n![[old/place#heading|example]]\n  ~~~\n"
        "> ```md\n> [[old/place]]\n> ```\n\n"
        "    [[old/place]]\n\n"
    )
    links = "See [[other/place]], [[place]] and ![[OLD/Place.md#Heading|`alias`]].\n"
    app.shared.write(path, examples + links, "t")
    app.shared.write("docs/destination.md", "# Destination\n", "t")

    def broken():
        rows = client.get("/api/health").json()["mcp"]["broken"]
        return [x["target"] for x in rows if x["path"] == path]

    assert broken() == ["other/place", "place", "OLD/Place.md"]
    fix = {"side": "mcp", "kind": "broken", "path": path, "target": "OLD/Place.md", "choice": "destination"}
    assert client.post("/api/health/apply", json=fix).is_success
    assert app.shared.read(path) == examples + links.replace("OLD/Place.md", "destination")
    assert broken() == ["other/place", "place"]
    # The remaining matching text is all code. A stale suggestion must not edit it.
    assert client.post("/api/health/apply", json=fix).status_code == 409
    assert app.shared.read(path) == examples + links.replace("OLD/Place.md", "destination")


def test_repair_rechecks_target_and_ignores_unclosed_fence(app, client):
    path = "docs/more-links.md"
    note = "[[new-page]] and [[new-page|caption]].\n~~~\n[[new-page]]\n[[not-a-link]]\n"
    app.shared.write(path, note, "t")
    app.shared.write("docs/another-page.md", "# Another page\n", "t")
    fix = {"side": "mcp", "kind": "broken", "path": path, "target": "new-page", "choice": "another-page"}
    app.shared.write("docs/new-page.md", "# New page\n", "t")
    assert client.post("/api/health/apply", json=fix).status_code == 409
    assert app.shared.read(path) == note
    assert not [x for x in client.get("/api/health").json()["mcp"]["broken"] if x["path"] == path]
