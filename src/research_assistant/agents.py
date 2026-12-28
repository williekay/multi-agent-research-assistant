"""The three agents: planner, researcher, writer.

Each agent is a plain object with one job and JSON-serializable in/out, so
the orchestrator can checkpoint every result and resume without re-running
finished work.
"""

from __future__ import annotations

from .corpus import Document
from .providers import ExtractiveProvider, TextProvider
from .text import keywords, score_sentence, split_sentences

# Facets every research question is broken into. Order is deliberate:
# understand it, weigh the upside, weigh the downside, decide what to do.
FACETS: list[tuple[str, str, list[str]]] = [
    (
        "background",
        "What is the background, and what are the key concepts and definitions?",
        ["overview", "definition", "how", "works", "types", "history"],
    ),
    (
        "benefits",
        "What evidence supports the benefits and effectiveness?",
        ["benefit", "efficiency", "savings", "performance", "results", "advantage"],
    ),
    (
        "risks",
        "What are the risks, limitations, and failure modes?",
        ["risk", "limitation", "problem", "cost", "challenge", "failure", "drawback"],
    ),
    (
        "practice",
        "What does good practice look like in implementation and operation?",
        ["install", "maintenance", "practice", "recommend", "operation", "planning"],
    ),
]


class Planner:
    """Breaks one research question into ordered sub-questions."""

    name = "planner"

    def plan(self, question: str) -> dict:
        question = question.strip()
        if not question:
            raise ValueError("research question must not be empty")
        topic_terms = keywords(question, limit=8)
        sub_questions = []
        for index, (facet, facet_question, facet_terms) in enumerate(FACETS, start=1):
            sub_questions.append(
                {
                    "id": f"research:{index}",
                    "facet": facet,
                    "question": facet_question,
                    "search_terms": sorted(set(topic_terms + facet_terms)),
                    "topic_terms": topic_terms,
                    "facet_terms": facet_terms,
                }
            )
        return {"question": question, "topic_terms": topic_terms, "sub_questions": sub_questions}


class Researcher:
    """Gathers cited findings for one sub-question from the documents."""

    name = "researcher"

    def __init__(self, provider: TextProvider | None = None, max_findings: int = 5) -> None:
        self.provider = provider or ExtractiveProvider()
        self.max_findings = max_findings

    def research(
        self,
        sub_question: dict,
        documents: list[Document],
        exclude_texts: set[str] | None = None,
    ) -> dict:
        topic_terms = sub_question.get("topic_terms", sub_question["search_terms"])
        facet_terms = sub_question.get("facet_terms", [])
        excluded = {text.lower() for text in (exclude_texts or set())}
        candidates: list[tuple[float, int, str, Document]] = []
        for doc_index, document in enumerate(documents):
            for sentence in split_sentences(document.text):
                if sentence.lower() in excluded:
                    continue
                # Facet terms count double: every section is about the same
                # topic, so the facet is what should separate the findings.
                score = score_sentence(sentence, topic_terms) + 2.0 * score_sentence(
                    sentence, facet_terms
                )
                if score > 0:
                    candidates.append((score, doc_index, sentence, document))
        # Highest score first; document order breaks ties deterministically.
        candidates.sort(key=lambda item: (-item[0], item[1], item[2]))

        findings: list[dict] = []
        seen_sentences: set[str] = set()
        per_source: dict[str, int] = {}
        for score, _, sentence, document in candidates:
            key = sentence.lower()
            if key in seen_sentences:
                continue
            # Cap findings per source so one document cannot dominate.
            if per_source.get(document.source_id, 0) >= 2:
                continue
            seen_sentences.add(key)
            per_source[document.source_id] = per_source.get(document.source_id, 0) + 1
            findings.append(
                {
                    "text": sentence,
                    "source_id": document.source_id,
                    "source_title": document.title,
                    "score": round(score, 3),
                }
            )
            if len(findings) >= self.max_findings:
                break

        return {
            "sub_question_id": sub_question["id"],
            "facet": sub_question["facet"],
            "question": sub_question["question"],
            "findings": findings,
            "sources_used": sorted(per_source),
        }


class Writer:
    """Composes the cited markdown report from the research results."""

    name = "writer"

    def __init__(self, provider: TextProvider | None = None) -> None:
        self.provider = provider or ExtractiveProvider()

    def write(self, question: str, research_results: list[dict], documents: list[Document]) -> dict:
        by_id = {doc.source_id: doc for doc in documents}
        cited: dict[str, Document] = {}

        all_sentences = [
            finding["text"] for result in research_results for finding in result["findings"]
        ]
        source_by_sentence = {
            finding["text"]: finding["source_id"]
            for result in research_results
            for finding in result["findings"]
        }
        summary = self.provider.summarize(all_sentences, question, max_sentences=3)

        lines: list[str] = [f"# Research report: {question}", ""]
        lines += ["## Summary", ""]
        if summary:
            cited_summary = []
            for sentence in summary:
                source_id = source_by_sentence.get(sentence)
                if source_id and source_id in by_id:
                    cited[source_id] = by_id[source_id]
                    cited_summary.append(f"{sentence} [{source_id}]")
                else:
                    cited_summary.append(sentence)
            lines.append(" ".join(cited_summary))
        else:
            lines.append("The available sources did not contain enough material to summarize.")
        lines.append("")

        for result in research_results:
            lines += [f"## {result['facet'].title()}: {result['question']}", ""]
            if not result["findings"]:
                lines += ["No relevant findings in the available sources.", ""]
                continue
            for finding in result["findings"]:
                source_id = finding["source_id"]
                if source_id in by_id:
                    cited[source_id] = by_id[source_id]
                lines.append(f"- {finding['text']} [{source_id}]")
            lines.append("")

        lines += ["## Sources", ""]
        if cited:
            for source_id in sorted(cited):
                doc = cited[source_id]
                lines.append(f"- [{source_id}] {doc.title} ({doc.origin})")
        else:
            lines.append("- No sources were cited.")
        lines += [
            "",
            "## Method",
            "",
            "A planner agent split the question into sub-questions, a researcher "
            "agent extracted cited findings from the source documents, and a writer "
            "agent composed this report. Findings are quoted from the sources, not "
            "generated, so each bullet can be checked against its citation.",
            "",
        ]
        return {
            "report_markdown": "\n".join(lines),
            "sources_cited": sorted(cited),
            "finding_count": sum(len(r["findings"]) for r in research_results),
        }
