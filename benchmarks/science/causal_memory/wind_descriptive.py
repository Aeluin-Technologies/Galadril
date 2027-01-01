"""Separate, explicit entry point for the descriptive WIND-49 protocol."""

from science.causal_memory.wind_replay import Plan, report

if __name__ == "__main__":
    report(Plan.DESCRIPTIVE)
