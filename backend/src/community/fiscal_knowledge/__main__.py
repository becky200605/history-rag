"""Generate evidence-backed review candidates without approving any of them."""

import argparse
import json
from pathlib import Path

from .models import Ontology
from .pipeline import PROMPT_VERSION, ask_model, build_candidates
from .sources import ROOT, Corpus, read_project_page
from .storage import Store

STAGES = {
    "ontology": {"initial"},
    "facts": {"baseline", "cross_document", "extension"},
    "extension": {"extension"},
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--kind", choices=STAGES, required=True)
    parser.add_argument("--stage", choices=("initial", "baseline", "cross_document", "extension"), required=True)
    parser.add_argument("--verify-local-source", action="store_true", help="Revalidate the fixture against the legacy reader")
    parser.add_argument("--audit-file", type=Path, help="Record model prompts, raw output and validation in a new local JSON file")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--model", help="Name in the existing history-rag model configuration")
    mode.add_argument("--replay", action="store_true", help="Replay checked source-based sample candidates")
    mode.add_argument("--input", type=Path, help="Queue manually edited candidate JSON under the same validators")
    args = parser.parse_args()
    if args.stage not in STAGES[args.kind]:
        parser.error("This evidence stage is not supported for the selected operation")

    if args.audit_file and not args.model:
        parser.error("--audit-file requires --model")

    store = Store(args.db)
    base_id = store.current()
    base = Ontology.model_validate(store.release(base_id)["ontology"]) if base_id else None
    sources = Corpus().evidence(args.stage, read_project_page if args.verify_local_source else None)
    if args.model:
        raw = ask_model(args.kind, sources, base, args.model, args.audit_file)
        provenance = {"mode": "model", "model": args.model, "prompt_version": PROMPT_VERSION}
    elif args.replay:
        raw = json.loads((ROOT / f"{args.kind}_{args.stage}.json").read_text(encoding="utf-8"))
        provenance = {"mode": "replay", "origin": "source-based hand-curated examples"}
    else:
        raw = json.loads(args.input.read_text(encoding="utf-8"))
        provenance = {"mode": "manual_input", "file": args.input.name}
    audit = json.loads(args.audit_file.read_text(encoding="utf-8")) if args.audit_file else None
    try:
        candidates = list(build_candidates(args.kind, raw, sources, base))
        ids = store.queue(base_id, candidates, {**provenance, "stage": args.stage})
        if audit is not None:
            audit.update(
                baseline_release_id=base_id,
                candidate_ids=ids,
                candidate_kinds=[k for k, _, _ in candidates],
                evidence_validation="passed",
            )
    except ValueError as exc:
        if audit is not None:
            audit.update(evidence_validation="failed", validation_error=str(exc))
        raise
    finally:
        if audit is not None:
            args.audit_file.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"base_release_id": base_id, "candidate_ids": ids, "provenance": provenance}, ensure_ascii=False))


if __name__ == "__main__":
    main()
