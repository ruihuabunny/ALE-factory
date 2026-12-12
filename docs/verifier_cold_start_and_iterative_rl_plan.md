# Verifier cold start and iterative SFT / RL for long-horizon tasks

Recorded: 2026-10-23.

Status: a decided future training direction; training has not yet been implemented. This document supplements the [Stage 6 task construction plan](stage6_task_construction_plan.md). Stage 6 continues to prioritize Eval; training model selection, data preparation, and execution will be arranged separately.

## 1. Core decision and motivation

First use answers and available execution records from successfully reproduced Stage 5 long-horizon tasks for SFT, providing a capability cold start for the verifier. Add direct verification training and assess its effectiveness, then use a fixed verifier version to provide outcome rewards for solver RL rollouts. As task difficulty increases, new error patterns appear, or the verifier exposes judgment weaknesses, add corresponding supervised data for SFT before the next RL round.

Prioritize this incremental training route without requiring general hard verifiers to be automatically generated for every workflow, or automatic discovery and removal of part of a dataset / instance as a prerequisite. Reliable executable numerical checks, existing tests, and reference implementations may still serve as verification tools and label evidence.

The immediate background for this direction:

- One package of Stage 5 runs and workspace artifacts reached approximately 949 MiB. Disk size is not token count, but long-horizon tasks involve many files, logs, and interrelated computational results.
- Specifying every verifier's filenames, formats, and instance correspondences only in the initial prompt does not guarantee that a candidate will correctly follow every submission convention at the end of a long task.
- Switching directly to a general agent judge still faces missed evidence retrieval, instance confusion, long-context forgetting, and incorrect judgments.
- Stage 5 already has successful reproduction materials that can initialize task understanding, tool use, and verification instead of relying entirely on a zero-shot judge.

SFT aims to learn task structure and verification methods. Actual data, code, and artifacts for new instances still need to be read with tools; do not assume the model weights memorize an entire workspace, and do not inline all 949 MiB as a single training example.

## 2. Distinguish capability initialization from direct verifier SFT

| SFT type | Inputs and supervision targets | Purpose |
|---|---|---|
| Reproduction / problem-solving capability SFT | Task and runtime environment → correctly reproduced code, usable tool calls, execution results, and final artifacts | Learn to complete the task and initialize domain capability for solver and verifier |
| Direct verification SFT | Task, implementation / artifacts to assess, permitted reference materials → verification actions, observed evidence, and correctness conclusions | Learn to locate evidence, check results, and distinguish correct, incorrect, and partially completed submissions |

Correct reproduction answers can support verifier cold start, but learning to solve does not automatically mean learning to judge whether someone else solved correctly. Do not assume a model can reliably serve as an RL verifier solely after SFT on reproduction answers.

Verification training should cover correct submissions and independently verified incorrect / partially completed submissions, especially examples that appear complete but have scientifically incorrect results. The verifier being trained may use files and tools; it need not be a classifier that reads final text alone.

Training records use observable tool calls, execution results, artifacts, and reasons for judgments; they do not depend on inaccessible internal model reasoning. Specific sample formats and long-trajectory segmentation will be designed later; this document does not add a new candidate submission schema.

## 3. Incremental iteration

| Stage | Main work | Output |
|---|---|---|
| Reference material preparation | Select successful Stage 5 reproductions whose scientific results have credible support; retain tasks, code, necessary artifacts, and execution records | Reference materials for the current difficulty |
| Cold start | Perform reproduction capability SFT and add direct verification SFT | Initial verifier |
| Admission evaluation | Evaluate verifier judgments using correct, incorrect, and partially completed submissions excluded from training | Current scope of applicability and known weaknesses |
| RL | Fix task requirements, acceptance rules, and verifier version; score solver rollouts | New solver and real rollout samples |
| Supervised update | Verify misjudgments and new error patterns in new samples; add credible harder reproductions where necessary, then conduct SFT | Updated verifier |
| Next round | Re-evaluate verifier and enter another RL round within its applicable scope | Incrementally expanded training curriculum |

Keep the verifier version fixed during an RL round so reward criteria do not drift as the verifier changes within a batch of rollouts. Use the updated verifier in a new training round and retain model version and evaluation settings.

As difficulty rises, add corresponding SFT data instead of assuming a low-difficulty verifier can reliably judge harder tasks. Retain representative data and evaluation for previous difficulty levels to observe degradation after updates.

## 4. Supervised data and basis for labels

Reusable materials include:

- Code, results, execution records, and necessary environment descriptions from successful Stage 5 reproductions.
- Incorrect results, partial results, and supporting evidence from verified historical attempts.
- Real errors and verifier misjudgments in new solver rollouts, independently verified.
- Control submissions constructed to test specific error recognition where the error's nature can be confirmed.

A historical attempt timing out, being interrupted, or returning failure does not automatically mean all its scientific results are wrong; distinguish locally correct results from unfinished parts using actual evidence.

The next verifier's training labels require an independent correctness basis, such as reliable mathematical / numerical checks, applicable reference implementations, auditable execution evidence, or human verification. Reference implementations can themselves be wrong; one successful execution does not make all outputs ground truth.

A previous verifier's predictions may serve as leads for review, but must not directly and circularly serve as correct labels for the next round. Otherwise misjudgments can be reinforced through iteration.

## 5. Relationship to current Stage 6 design

Stage 6 continues constructing complete workflow tasks, candidate initial copies, private reference materials, and public task requirements. The existing `reproduction/` remains the result entry point; this document does not introduce fixed per-instance filenames, uniform JSON, or dedicated solving-function requirements.

Successful Stage 5 reproduction materials support reference answers, capability SFT, and verification training-data preparation. Training sample selection, verifier training, and solver RL are later training work and are not additional conditions for Stage 6 construction to be complete.

A hidden-dataset splitting agent, general verifier adapter, or complex judge orchestration is not currently a prerequisite for this training route. Stable interfaces and reliable checks already present in specific tasks may be reused; additional interface requirements need separate design and must be disclosed to the candidate.

SFT also does not replace instance binding or actual evidence reading. File discovery, input-output relationships, and result verification should be real work in the tool environment included in training and evaluation, not relationships assumed to always be encoded in the weights.

## 6. Verifier role and evaluation

This plan trains a **model-based outcome verifier**. ORM / PRM distinguishes rewards for final results versus process; hard / model-based distinguishes the judgment mechanism. A verifier that uses tools and checks multiple final objectives can still produce an outcome reward.

SFT does not automatically make a verifier a deterministic hard verifier or solve context-length limits. The present hypothesis is that domain capability and verification training can improve judgment quality; this requires actual validation on long-horizon reproduction tasks.

Before each RL round, assess:

- The rate at which incorrect / incomplete submissions are accepted, especially claims of success with actually incorrect results.
- The rate at which correct submissions are rejected, including misjudgments due to changed file organization.
- Rates of unassessable cases and verifier execution failures.
- Consistency of repeated judgments; consistency does not imply correctness, so controls with known answers are needed.
- Performance on workflows / repos excluded from training, distinguishing generalization from memorization of reference answers.

Task requirements, reference answers, and the verifier's scope of applicability should be explicit. Record missing necessary results, scientific-computing errors, insufficient evidence, and verifier execution failures separately. Their exact mapping to reward, retry, or review will be determined separately.

## 7. Future work

1. Select the first batch of reviewed, successful Stage 5 reproductions and organize available answers and execution records.
2. Select a verifier base model, training method, and reference materials accessible during training / inference.
3. Determine organization of capability SFT and verification SFT data, adding verified positive and negative examples and partially completed samples.
4. Establish a verification control set excluded from training and define evaluation criteria for entering RL.
5. Implement reward mapping, the solver RL interface, and supervised updates after difficulty increases.

This document records the training direction; it does not claim that the above training, evaluation, or RL interfaces have already been implemented.

## 8. Related research

The following work offers relevant training ideas; it does not establish that this project's long-horizon file / tool environment and RL loop have been validated:

- [Generative Verifiers: Reward Modeling as Next-Token Prediction](https://arxiv.org/abs/2408.15240): jointly trains verification and problem solving through next-token prediction.
- [V-STaR: Training Verifiers for Self-Taught Reasoners](https://arxiv.org/abs/2402.06457): iteratively trains reasoners and verifiers using correct and incorrect solutions; its verifier mainly selects candidate solutions, unlike this plan's long-horizon agent RL scenario.
