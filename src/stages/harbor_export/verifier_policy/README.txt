Codex bubblewrap setup inside the ALE separate verifier

These policies are copied from OpenClaw commit
75be4d0f93324db4b2e9ed81e5e2c5f433cf33d0.
https://github.com/openclaw/openclaw/tree/75be4d0f93324db4b2e9ed81e5e2c5f433cf33d0/scripts/lib/codex-live-docker-security

OpenClaw derives the seccomp profile from Moby/Docker 28.0.4's default
profile. Its appended rules permit bubblewrap's user/mount/PID/IPC/network
namespace setup, mount, pivot_root, detached umount2 and a final user namespace.
Other rules and the default EPERM action are retained. The profile is applied
to the whole verifier container. It identifies syscalls, not executable names.
The exporter enables no-new-privileges and drops SYS_ADMIN. The inner Codex
sandbox remains responsible for read-only shell access to grading inputs.

For hosts with AppArmor, apparmor.profile is a template for an administrator
to load under a chosen, dedicated name on the actual Docker daemon host.
Replace @OPENCLAW_CODEX_LIVE_PROFILE@ in the template before loading it.
Set verifier_apparmor_profile in configs/_shared/harbor_export.yaml to that name.
The checker/update CLI accepts the same name as --apparmor-profile.
An already running container must finish before removing a profile it uses.
Docker Desktop and a WSL distribution may use different policy namespaces.

See LICENSE and NOTICE for upstream attribution and Apache-2.0 terms.
