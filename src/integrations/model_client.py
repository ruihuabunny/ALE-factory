"""Goal: Provide a shared model-call boundary for the factory's semantic agents.

Planned inputs:
    Configured model identity, versioned prompts, public or trusted context, output schema, and call budget.
Planned outputs:
    Model responses, structured-output candidates, usage records, and invocation failures.

Responsibilities:
    Record model and prompt identity, consumed resources, and tool-call observations.
    Expose model output for contract validation instead of assuming generated fields are valid.
    Allow bounded invocation retries while leaving stage retries and admission to the pipeline.
    Keep evaluated-agent harness execution in its adapter and expose only authorized context to each role.

Related modules:
    src/agents/
    src/agents/prompts/README.md
    src/contracts/validation.py

This module is a documentation scaffold; its types and runtime behavior are not implemented yet.
"""
