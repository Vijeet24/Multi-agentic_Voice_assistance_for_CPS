"""Entry points: ``run_query`` for the API, ``run`` for batch/CLI use.

    python -m multi_agent.main "What is the latest RFID status?"
    run_crew                       # runs the default batch of questions
"""

from __future__ import annotations

import sys

from multi_agent.crew import CrewResult, IndustrialSystemCrew

DEFAULT_QUERIES = (
    "Trace the RFID to PLC network path",
    "What software is used on Workstations 1-4?",
    "Summarize Cognex camera maintenance guidance",
    "What is the latest RFID status?",
    "Show historical metrics from the dataset",
    "Plot historical RFID RSSI trends",
)


def run_query(user_query: str) -> CrewResult:
    industrial_crew = IndustrialSystemCrew().crew()
    return industrial_crew.kickoff(inputs={"user_query": user_query})


def run(queries: tuple[str, ...] | list[str] | None = None) -> list[CrewResult]:
    results = []
    for query in queries or DEFAULT_QUERIES:
        result = run_query(query)
        results.append(result)
        print(f"\n=== {query}\n[{result.mode} | {result.role}]\n{result.answer}")
        if result.sources:
            print("Sources: " + ", ".join(result.sources))
    return results


def cli() -> None:
    from multi_agent.env import load_env

    load_env()
    args = sys.argv[1:]
    run([" ".join(args)] if args else None)


if __name__ == "__main__":
    cli()
