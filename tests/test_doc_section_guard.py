"""A section write never drops the sections under it: a section spans the headings below it (a
title anchor spans the whole document), so a text that leaves them out is refused, for database
and file documents alike, and nothing is written."""

from pathlib import Path

import pytest

from relaybay.domain import memory as mem
from relaybay.domain.errors import ValidationError
from relaybay.service import Service
from tests.test_doc_file_writes import acme, add, outside  # noqa: F401  (fixtures)

CHANGE_DOC = (
    "# spec-demo-1 — Gift cards\n\nBranch `feature/gift-cards`. Rules are a PROPOSAL.\n\n"
    "## spec#checkout\n\nADDED: ### Gift cards\n\nPay part with a gift card.\n\n"
    "## spec#refunds\n\nCHANGED: back to the gift card."
)
INTRO = "# spec-demo-1 — Gift cards\n\nBranch `feature/gift-cards`. Rules taken by the coordinator."


def test_the_title_section_spans_the_whole_document() -> None:
    title = mem.sections(CHANGE_DOC)[0]
    assert (title.start, title.end) == (0, len(CHANGE_DOC.split("\n")))


@pytest.mark.parametrize("text", [INTRO, INTRO.split("\n\n", 1)[1]])
def test_a_title_write_without_the_sections_under_it_is_refused(text: str) -> None:
    with pytest.raises(ValidationError, match=r"speccheckout, specrefunds.*nothing was written"):
        mem.replace_section(CHANGE_DOC, "spec-demo-1-gift-cards", text)


def test_section_writes_that_keep_their_headings_still_work() -> None:
    # A section without sections under it; a rename; the whole title section with a new intro.
    out = mem.replace_section(CHANGE_DOC, "specrefunds", "CHANGED: to the card.")
    assert out.endswith("## spec#refunds\n\nCHANGED: to the card.")
    out = mem.replace_section(CHANGE_DOC, "specrefunds", "## spec#returns\nTo the card.")
    assert out.endswith("## spec#returns\nTo the card.")
    whole = mem.section_text(CHANGE_DOC, "spec-demo-1-gift-cards")
    new = whole.replace("Rules are a PROPOSAL.", "Rules taken.")
    assert mem.replace_section(CHANGE_DOC, "spec-demo-1-gift-cards", new) == new


def test_a_text_that_drops_a_subsection_is_refused() -> None:
    body = "# T\n\n## A\none\n\n### A1\ntwo\n\n### A2\nthree\n\n## B\nfour"
    with pytest.raises(ValidationError, match=r"'a' spans 2 section\(s\).*\(a2\)"):
        mem.replace_section(body, "a", "## A\none\n\n### A1\ntwo")
    # An opened code fence that would swallow the headings after it counts as dropping them.
    with pytest.raises(ValidationError, match="nothing was written"):
        mem.replace_section(body, "a2", "```\ncode")


async def test_a_stored_document_keeps_its_text_when_a_title_write_is_refused(
    acme: Service,  # noqa: F811
) -> None:
    await acme.update_document("acme-shop", "spec-demo-1", CHANGE_DOC, "first", 0)
    with pytest.raises(ValidationError, match="nothing was written"):
        await acme.update_document(
            "acme-shop", "spec-demo-1", INTRO, "intro", 1, section="spec-demo-1-gift-cards"
        )
    found, text = await acme.get_document("acme-shop", "spec-demo-1")
    assert found.version == 1 and text == CHANGE_DOC
    # A section without sections under it changes alone.
    saved = await acme.update_document(
        "acme-shop", "spec-demo-1", "CHANGED: to the card.", "refunds", 1, section="specrefunds"
    )
    _, text = await acme.get_document("acme-shop", "spec-demo-1")
    assert saved.version == 2
    assert text == CHANGE_DOC.replace("back to the gift card.", "to the card.")


async def test_a_file_document_keeps_its_file_when_a_title_write_is_refused(
    acme: Service,  # noqa: F811
    outside: Path,  # noqa: F811
) -> None:
    path = outside / "spec.md"
    path.write_bytes(CHANGE_DOC.encode() + b"\n")
    before = path.read_bytes()
    doc = await add(acme, path)
    with pytest.raises(ValidationError, match="nothing was written"):
        await acme.update_document(
            "acme-shop", "spec", INTRO, "intro", doc.version, section="spec-demo-1-gift-cards"
        )
    assert path.read_bytes() == before
    await acme.update_document(
        "acme-shop", "spec", "CHANGED: to the card.", "refunds", doc.version, section="specrefunds"
    )
    assert path.read_bytes() == before.replace(b"back to the gift card.", b"to the card.")
