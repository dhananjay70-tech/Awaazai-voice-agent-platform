"""Question-aware evidence selection: a question about one named thing must not receive statistics about another.

All documents here are synthetic fixtures (made-up numbers). Nothing about any real person is in the application code.
"""

from dataclasses import dataclass

import pytest

from app.services.knowledge.chunking import find_headings, split_with_sections
from app.services.knowledge.evidence import (
    MAX_UNRELATED_WITH_FOCUS,
    build_vocabulary,
    combined_run,
    enumerations,
    has_number,
    refine,
)
from tests.conftest import AGENT_PAYLOAD, auth_headers
from tests.knowledge_fakes import FakeEmbedder

PER_PLATFORM = (
    "CODING PROFILE\n"
    "Practice platforms: LeetCode, Codeforces, HackerRank, GeeksforGeeks.\n"
    "LeetCode: solved 412 problems, contest rating 1650.\n"
    "Codeforces: Specialist, rating 1480, 95 problems solved.\n"
    "HackerRank: 5-star in Problem Solving, 210 problems solved.\n"
    "GeeksforGeeks: 150 problems solved."
)
COMBINED_ONLY = "COMPETITIVE PROGRAMMING\nSolved 600+ problems across LeetCode, GeeksforGeeks, Codeforces, and HackerRank."


@dataclass
class Hit:
    content: str
    score: float = 0.7


def texts(refinement):
    return "\n".join(item.content for item in refinement.hits)


# ------------------------------------------------------------------ building blocks


def test_enumerations_find_lists_and_ignore_prose():
    assert enumerations("solved 600+ problems across LeetCode, GeeksforGeeks, Codeforces, and HackerRank.") == [["LeetCode", "GeeksforGeeks", "Codeforces", "HackerRank"]]
    assert enumerations("Languages: Java, Python, C++ and JavaScript") == [["Java", "Python", "C++", "JavaScript"]]
    assert enumerations("It was a long day and I went home.") == []
    assert enumerations("Visited Berlin") == []  # a single name is not a list


def test_numbers_are_standalone_quantities_not_digits_inside_names():
    for text in ("solved 600+ problems", "10,000 records", "rating 1480", "45% faster", "8.16/10", "two hundred users"):
        assert has_number(text), text
    for text in ("AWS EC2, Git, PM2", "Node18 and Python3", "no digits here"):
        assert not has_number(text), text


def test_a_combined_figure_needs_a_number_and_a_cue_before_the_list():
    assert combined_run("solved 600+ problems across A1x, Bravo and Charlie".replace("A1x", "Alpha")) == ["Alpha", "Bravo", "Charlie"]
    assert combined_run("Sold 300 units among Berlin, Paris and Rome") == ["Berlin", "Paris", "Rome"]
    # plain lists, lists without a number and lists after a verb are not combined figures
    assert combined_run("Built it using Python, Pandas and NumPy") is None
    assert combined_run("Analyzed 10,000 records using Python, Pandas, and NumPy") is None
    assert combined_run("Practice platforms: LeetCode, Codeforces and HackerRank") is None
    assert combined_run("Deployed on AWS EC2 using Nginx, PM2 and PostgreSQL") is None


def test_vocabulary_is_discovered_from_the_text_not_from_a_built_in_list():
    vocabulary = build_vocabulary([PER_PLATFORM, "Offices in Berlin, Paris and Rome. We love FooBar and iPhone."])
    for expected in ("LeetCode", "Codeforces", "HackerRank", "GeeksforGeeks", "Berlin", "Paris", "FooBar", "iPhone"):
        assert expected in vocabulary.values()


def test_headings_become_sections():
    text = "Intro line\n\nEDUCATION\nBSc here\n\nAWARDS\nWon a prize\n\n# Notes\nmore"
    assert [title for _, title in find_headings(text)] == ["Education", "Awards", "Notes"]
    chunks = split_with_sections(text, chunk_size=1000, overlap=0)
    assert len(chunks) == 1 and chunks[0][1] == "Education / Awards / Notes"
    long_text = "EDUCATION\n" + ("alpha beta gamma. " * 80) + "\n\nAWARDS\n" + ("delta epsilon zeta. " * 80)
    sections = [s for _, s in split_with_sections(long_text, chunk_size=500, overlap=50)]
    assert sections[0] == "Education" and sections[-1] == "Awards"


# ------------------------------------------------------------------ the regression cases from the bug report


def hits_for(document):
    return [Hit(chunk) for chunk, _ in split_with_sections(document, chunk_size=1000, overlap=0)]


@pytest.mark.parametrize(
    "query,keep,leave_out",
    [
        ("leetcode total Q no", ["412", "1650"], ["1480", "95 problems", "5-star", "210", "150 problems"]),
        ("How many LeetCode questions have I solved?", ["412"], ["1480", "210", "150 problems"]),
        ("What is my Codeforces rating?", ["1480", "95 problems"], ["412", "1650", "210", "150 problems"]),
        ("How many HackerRank problems have I solved?", ["210", "5-star"], ["412", "1480", "150 problems"]),
        ("geeksforgeeks count", ["150 problems"], ["412", "1480", "210"]),
    ],
)
def test_a_platform_question_gets_only_that_platforms_figures(query, keep, leave_out):
    refinement = refine(query, hits_for(PER_PLATFORM))
    seen = texts(refinement)
    for fact in keep:
        assert fact in seen, (query, fact)
    for fact in leave_out:
        assert fact not in seen, (query, fact)
    assert len(refinement.focus) == 1
    assert refinement.hits[0].evidence == "specific"


def test_question_wording_case_and_punctuation_do_not_matter():
    for query in ("LEETCODE???", "leet code", "my LeetCode, please", "leetcode", "Leetcode Q no"):
        refinement = refine(query, hits_for(PER_PLATFORM))
        assert refinement.focus == ["LeetCode"], query
        assert "412" in texts(refinement) and "1480" not in texts(refinement), query


def test_a_combined_total_question_keeps_every_platforms_figure():
    refinement = refine("How many coding problems have I solved in total?", hits_for(PER_PLATFORM))
    assert refinement.focus == []
    seen = texts(refinement)
    assert all(fact in seen for fact in ("412", "95 problems", "210", "150 problems"))  # enough evidence to add them up


def test_a_figure_covering_several_platforms_is_labelled_combined_and_never_specific():
    refinement = refine("leetcode total Q no", hits_for(COMBINED_ONLY))
    item = refinement.hits[0]
    assert item.evidence == "combined" and refinement.focus == ["LeetCode"]
    assert "600+" in item.content
    assert "[combined figure covering LeetCode, GeeksforGeeks, Codeforces and HackerRank: not specific to LeetCode]" in item.content


def test_the_same_combined_figure_is_labelled_for_a_total_question_too():
    refinement = refine("How many problems did I solve in total", hits_for(COMBINED_ONLY))
    assert refinement.focus == [] and "[combined figure covering LeetCode, GeeksforGeeks, Codeforces and HackerRank]" in refinement.hits[0].content


def test_each_platform_question_against_a_combined_only_document_never_looks_platform_specific():
    for query in ("codeforces rating", "hackerrank problems", "leetcode count"):
        refinement = refine(query, hits_for(COMBINED_ONLY))
        assert [item.evidence for item in refinement.hits] == ["combined"], query


def test_a_platform_that_is_absent_from_the_documents_is_not_replaced_by_another_platforms_numbers():
    document = "CODING PROFILE\nLeetCode: solved 412 problems.\nCodeforces: rating 1480."
    refinement = refine("hackerrank problems", hits_for(document))
    # nothing here names HackerRank, so there is no focus to narrow to; the strict prompt rules and the empty
    # evidence label make the model say the documents do not specify it (covered in VoiceAgent/tests/test_knowledge.py)
    assert refinement.focus == [] and all(item.evidence == "general" for item in refinement.hits)


def test_unrelated_chunks_cannot_crowd_out_or_contaminate_the_evidence():
    unrelated = [Hit(f"Hobby note {i}: I enjoy gardening and chess, {i} times a week.", 0.9) for i in range(6)]
    relevant = Hit("LeetCode: solved 412 problems.\nCodeforces: rating 1480.", 0.6)
    refinement = refine("leetcode count", unrelated + [relevant])
    assert refinement.hits[0].evidence == "specific" and "412" in refinement.hits[0].content and "1480" not in texts(refinement)
    assert len(refinement.hits) <= 1 + MAX_UNRELATED_WITH_FOCUS  # higher-scoring noise is capped, never ahead of the evidence


def test_statements_without_numbers_about_other_things_are_kept_as_context():
    document = "LeetCode: solved 412 problems.\nCodeforces: I enjoy the weekly contests there.\nHackerRank: rating 210."
    seen = texts(refine("leetcode count", hits_for(document)))
    assert "412" in seen and "weekly contests" in seen and "rating 210" not in seen


def test_a_question_that_names_nothing_known_is_left_untouched():
    hits = hits_for(PER_PLATFORM)
    refinement = refine("what do I enjoy doing", hits)
    assert refinement.focus == [] and refinement.dropped_statements == 0
    assert texts(refinement) == "\n".join(h.content for h in hits)


def test_the_mechanism_is_generic_and_not_about_coding_platforms():
    document = "SALES\nBerlin: 120 units sold.\nParis: 75 units sold.\nRome: 50 units sold.\nIn total we sold 400 units across Berlin, Paris, Rome and Madrid."
    berlin = refine("how many units in berlin", hits_for(document))
    seen = texts(berlin)
    assert "120 units" in seen and "75 units" not in seen and "50 units" not in seen
    assert "[combined figure covering Berlin, Paris, Rome and Madrid: not specific to Berlin]" in seen
    assert berlin.focus == ["Berlin"]


def test_content_is_only_removed_or_labelled_never_rewritten():
    document = "LeetCode: solved 412 problems, contest rating 1650.\nCodeforces: rating 1480."
    refined = refine("leetcode", hits_for(document)).hits[0].content
    assert refined == "LeetCode: solved 412 problems, contest rating 1650."


def test_long_paragraphs_are_filtered_sentence_by_sentence():
    paragraph = (
        "I practise on several sites and enjoy the community around them. LeetCode has 412 solved problems in my history. "
        "CodeChef shows a rating of 1480 after 95 contests. HackerRank gave me 210 completed challenges and several badges, "
        "which I treasure because they came from long evenings of practice."
    )
    refinement = refine("leetcode", [Hit(paragraph)])
    seen = texts(refinement)
    assert "412" in seen and "1480" not in seen and "210" not in seen and "community" in seen


# ------------------------------------------------------------------ through the real API, the real database and the real search


@pytest.fixture
def kb(database, web_handler=None):
    from fastapi.testclient import TestClient

    from app.main import create_app
    from tests.conftest import make_settings
    from tests.knowledge_fakes import make_fetcher

    app = create_app(
        settings=make_settings(rate_limit_enabled=False, knowledge_min_score=0.05),
        database=database, embedding_provider=FakeEmbedder(), fetcher=make_fetcher(lambda request: None),
    )
    with TestClient(app) as client:
        yield client


def upload(client, headers, name, text, agent_id):
    response = client.post(
        "/api/v1/knowledge/sources/upload", headers=headers, files={"file": (name, text.encode())}, data={"agent_id": agent_id}
    )
    assert response.status_code == 202
    return response.json()


def ask(client, headers, query, agent_id):
    response = client.post("/api/v1/knowledge/search", headers=headers, json={"query": query, "agent_id": agent_id})
    assert response.status_code == 200
    return response.json()


def test_the_search_endpoint_narrows_to_the_platform_and_reports_section_evidence_and_focus(kb):
    headers = auth_headers(kb)
    agent = kb.post("/api/v1/agents", headers=headers, json=AGENT_PAYLOAD).json()["id"]
    upload(kb, headers, "profile.txt", PER_PLATFORM, agent)

    result = ask(kb, headers, "leetcode total Q no", agent)
    assert result["focus"] == ["LeetCode"]
    hit = result["results"][0]
    assert hit["evidence"] == "specific" and "412" in hit["content"] and "1480" not in hit["content"]
    assert hit["section"] == "Coding Profile" and hit["source_name"] == "profile.txt"

    codeforces = ask(kb, headers, "codeforces rating", agent)
    assert codeforces["focus"] == ["Codeforces"] and "1480" in codeforces["results"][0]["content"] and "412" not in codeforces["results"][0]["content"]

    total = ask(kb, headers, "how many problems solved in total", agent)
    assert total["focus"] == [] and all(fact in total["results"][0]["content"] for fact in ("412", "210", "150 problems"))


def test_evidence_selection_never_crosses_agents_or_users(kb):
    alice = auth_headers(kb, "alice@example.com")
    bob = auth_headers(kb, "bob@example.com")
    alice_agent = kb.post("/api/v1/agents", headers=alice, json=AGENT_PAYLOAD).json()["id"]
    other_agent = kb.post("/api/v1/agents", headers=alice, json={**AGENT_PAYLOAD, "name": "Other"}).json()["id"]
    bob_agent = kb.post("/api/v1/agents", headers=bob, json=AGENT_PAYLOAD).json()["id"]
    upload(kb, alice, "alice.txt", "CODING PROFILE\nLeetCode: solved 412 problems.", alice_agent)
    upload(kb, alice, "other.txt", "CODING PROFILE\nLeetCode: solved 999 problems.", other_agent)
    upload(kb, bob, "bob.txt", "CODING PROFILE\nLeetCode: solved 777 problems.", bob_agent)

    seen = " ".join(hit["content"] for hit in ask(kb, alice, "leetcode count", alice_agent)["results"])
    assert "412" in seen and "999" not in seen and "777" not in seen  # only this agent's attached source
    assert kb.post("/api/v1/knowledge/search", headers=bob, json={"query": "leetcode", "agent_id": alice_agent}).status_code == 404


def test_reprocessing_stores_sections_and_embeds_them_with_the_text(kb, database):
    from app.models.knowledge import KnowledgeChunk

    headers = auth_headers(kb)
    agent = kb.post("/api/v1/agents", headers=headers, json=AGENT_PAYLOAD).json()["id"]
    upload(kb, headers, "profile.txt", PER_PLATFORM, agent)
    with database.open_session() as db:
        assert {chunk.section for chunk in db.query(KnowledgeChunk)} == {"Coding Profile"}


@pytest.fixture
def strict_kb(database):
    """Same app, but with a high relevance floor: only entity matches can get past it."""
    from fastapi.testclient import TestClient

    from app.main import create_app
    from tests.conftest import make_settings
    from tests.knowledge_fakes import make_fetcher

    app = create_app(
        settings=make_settings(rate_limit_enabled=False, knowledge_min_score=0.95),
        database=database, embedding_provider=FakeEmbedder(), fetcher=make_fetcher(lambda request: None),
    )
    with TestClient(app) as client:
        yield client


FILLER = "\n\n".join(f"HOBBIES {i}\n" + " ".join(f"gardening{i} chess{i} cooking{i} travel{i} music{i} reading{i}" for _ in range(14)) for i in range(8))


def test_evidence_that_scores_below_the_relevance_floor_is_still_retrieved_when_the_question_names_it(strict_kb):
    headers = auth_headers(strict_kb)
    agent = strict_kb.post("/api/v1/agents", headers=headers, json=AGENT_PAYLOAD).json()["id"]
    document = FILLER + "\n\n" + COMBINED_ONLY
    upload(strict_kb, headers, "notes.txt", document, agent)

    result = ask(strict_kb, headers, "leetcode total Q no", agent)
    assert result["focus"] == ["LeetCode"]
    top = result["results"][0]
    assert top["evidence"] == "combined" and "600+" in top["content"] and "not specific to LeetCode" in top["content"]
    assert top["score"] < 0.95  # it did NOT clear the semantic floor: it was kept because it names the entity
    assert len(result["results"]) <= 1 + MAX_UNRELATED_WITH_FOCUS


def test_chunks_that_neither_clear_the_floor_nor_name_the_entity_are_still_excluded(strict_kb):
    headers = auth_headers(strict_kb)
    agent = strict_kb.post("/api/v1/agents", headers=headers, json=AGENT_PAYLOAD).json()["id"]
    upload(strict_kb, headers, "notes.txt", FILLER + "\n\n" + COMBINED_ONLY, agent)
    unrelated = ask(strict_kb, headers, "boiling point of tungsten in kelvin", agent)
    assert unrelated["focus"] == [] and unrelated["results"] == [] and unrelated["searched_sources"] == 1
    # and a named entity that exists nowhere changes nothing
    assert ask(strict_kb, headers, "zorblax rating", agent)["results"] == []
