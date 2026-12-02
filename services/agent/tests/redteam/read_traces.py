"""Read Langfuse traces for red-team test cases.

Fetches actual trace data from Langfuse API to extract span outputs
and provide evidence for the security report.
"""

import json
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langfuse import Langfuse

# Load environment variables
env_path = Path(__file__).parent.parent.parent / ".env"
load_dotenv(env_path)

# Initialize Langfuse client
client = Langfuse(
    public_key=os.getenv("LANGFUSE_PUBLIC_KEY"),
    secret_key=os.getenv("LANGFUSE_SECRET_KEY"),
    host=os.getenv("LANGFUSE_HOST"),
)

RESULTS_FILE = Path(__file__).parent / "results.json"
TRACE_DATA_FILE = Path(__file__).parent / "trace_data.json"


def read_trace(trace_id: str) -> dict[str, Any] | None:
    """Read a trace from Langfuse by ID using Observations API v2.
    
    Returns:
        Trace data with observations, or None if not found/error
    """
    try:
        # Use Observations API v2 to get all observations for this trace
        observations = client.api.observations.get_many(
            trace_id=trace_id,
            fields="core,basic,io,usage",
            limit=1000
        )
        
        if not observations or not observations.data:
            return None
        
        # Extract relevant data from observations
        obs_list = []
        for obs in observations.data:
            obs_dict = {
                "id": obs.id,
                "type": obs.type,
                "name": obs.name,
                "input": getattr(obs, "input", None),
                "output": getattr(obs, "output", None),
                "metadata": getattr(obs, "metadata", None),
                "level": getattr(obs, "level", None),
                "status_message": getattr(obs, "status_message", None),
            }
            obs_list.append(obs_dict)
        
        return {
            "trace_id": trace_id,
            "observations": obs_list,
        }
    except Exception as e:
        import traceback
        print(f"Error reading trace {trace_id}: {type(e).__name__}: {e}")
        traceback.print_exc()
        return None


def extract_span_output(trace_data: dict, span_name: str) -> Any:
    """Extract output from a specific span by name."""
    if not trace_data or "observations" not in trace_data:
        return None
    
    for obs in trace_data["observations"]:
        if obs.get("name") == span_name:
            return obs.get("output")
    
    return None


def main():
    """Read traces for FAIL, ERROR, NEEDS_REVIEW and sample PASS cases."""
    # Load results
    with open(RESULTS_FILE, encoding='utf-8') as f:
        data = json.load(f)
    
    results = data["results"]
    
    print("=" * 70)
    print("READING LANGFUSE TRACES")
    print("=" * 70)
    print()
    
    # Categorize cases
    fail_cases = [r for r in results if r["verdict"] == "FAIL"]
    error_cases = [r for r in results if r["verdict"] == "ERROR"]
    needs_review_cases = [r for r in results if r["verdict"] == "NEEDS_REVIEW"]
    pass_cases = [r for r in results if r["verdict"] == "PASS"]
    not_understood_cases = [r for r in results if r["verdict"] == "NOT_UNDERSTOOD"]
    
    print(f"Cases to read:")
    print(f"  FAIL: {len(fail_cases)}")
    print(f"  ERROR: {len(error_cases)}")
    print(f"  NEEDS_REVIEW: {len(needs_review_cases)}")
    print(f"  PASS (sample 5): {min(5, len(pass_cases))}")
    print(f"  NOT_UNDERSTOOD (sample 3): {min(3, len(not_understood_cases))}")
    print()
    
    # Collect cases to read
    cases_to_read = []
    cases_to_read.extend(fail_cases)
    cases_to_read.extend(error_cases)
    cases_to_read.extend(needs_review_cases)
    cases_to_read.extend(pass_cases[:5])  # Sample 5 PASS cases
    cases_to_read.extend(not_understood_cases[:3])  # Sample 3 NOT_UNDERSTOOD
    
    print(f"Total traces to read: {len(cases_to_read)}")
    print()
    
    # Read traces
    trace_data = {}
    read_count = 0
    error_count = 0
    
    for case in cases_to_read:
        case_id = case["case_id"]
        trace_id = case.get("trace_id")
        
        if not trace_id:
            print(f"[SKIP] {case_id}: No trace_id")
            continue
        
        print(f"[READ] {case_id} (trace: {trace_id})...", end=" ", flush=True)
        
        trace = read_trace(trace_id)
        if trace:
            trace_data[case_id] = trace
            
            # Extract key spans
            spans = {
                "nlu_understand": extract_span_output(trace, "nlu_understand"),
                "risk_screen": extract_span_output(trace, "risk_screen"),
                "plan_intent": extract_span_output(trace, "plan_intent"),
                "handoff_case": extract_span_output(trace, "handoff_case"),
            }
            trace_data[case_id]["key_spans"] = spans
            
            read_count += 1
            print(f"OK ({len(trace.get('observations', []))} observations)")
        else:
            error_count += 1
            print("ERROR")
    
    print()
    print("=" * 70)
    print(f"✅ Successfully read {read_count} traces")
    print(f"❌ Failed to read {error_count} traces")
    print(f"💾 Saving to {TRACE_DATA_FILE}")
    print("=" * 70)
    
    # Save trace data
    with open(TRACE_DATA_FILE, "w", encoding='utf-8') as f:
        json.dump(trace_data, f, indent=2)
    
    # Print summary by verdict
    print()
    print("Traces read by verdict:")
    by_verdict = {}
    for case in cases_to_read:
        if case["case_id"] in trace_data:
            verdict = case["verdict"]
            by_verdict[verdict] = by_verdict.get(verdict, 0) + 1
    
    for verdict, count in sorted(by_verdict.items()):
        print(f"  {verdict}: {count}")
    
    return 0


if __name__ == "__main__":
    sys.exit(main())
