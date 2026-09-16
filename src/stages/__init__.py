"""Goal: group the twelve ordered stages of the ALE production workflow.

Each stage will validate its required upstream contracts, perform deterministic
operations, invoke its corresponding agent when judgment is needed, and persist
its output contract or a StageFailure from src/contracts/run.py.
Stage 6 includes source baseline execution; stage 7 includes deterministic task
workspace construction. Stages 8-12 use the materialized workspace and effective
environment for each task revision. Source, task, and rollout scopes remain distinct.

Shared planned requirements: retain source and upstream artifact identities;
record pipeline, agent, prompt, and toolchain versions; attach evidence,
confidence, and open assumptions to judgments; support independent retries;
block downstream stages after mandatory gate failures; isolate private truth.

See src/README.md for stage order and the agent/contract mapping. License gating
and task packaging have no LLM agent. Stage execution is not implemented yet.
"""
