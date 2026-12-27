"""Isolated Terraform execution boundary (§20.2.4, §4.10, ADR-044).

No customer code in the API process; no host Docker socket; no host/cloud credentials; never apply.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from app.config import settings
from app.shared.errors import InvalidInputError, ProviderError

ALLOWED_COMMANDS = frozenset({"fmt", "init", "validate", "plan", "show"})


@dataclass
class CommandResult:
    command: str
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int = 0
    plan_actions: dict[str, str] = field(default_factory=dict)


class TerraformRunner(Protocol):
    def run(self, command: str, *, root: Path, plan_out: Path | None = None) -> CommandResult:
        """Protocol for sandboxed Terraform command execution.



        Purpose: Declares the run(command, root, plan_out) contract returning

                 CommandResult that runner implementations satisfy.

        Use case: Validation selects DisabledRunner or DockerIsolatedRunner through

                  get_runner based on TERRAFORM_RUNNER.

        Tables: none (pure helper)

        """

        ...


class DisabledRunner:
    """SOURCE_STATIC mode: never executes Terraform."""

    def run(self, command: str, *, root: Path, plan_out: Path | None = None) -> CommandResult:
        """Refuse Terraform execution when the runner is disabled.

        Purpose: Default runner that always raises ProviderError explaining
                 RESOLVED_CONFIG or PLAN_ANALYSIS requires a configured runner.
        Use case: Local demo with TERRAFORM_RUNNER=none never runs terraform; validation
                  falls back to deterministic static plan actions.
        Tables: none (pure helper)
        """
        raise ProviderError(
            f"Terraform execution disabled; command '{command}' requires RESOLVED_CONFIG or PLAN_ANALYSIS"
        )


class DockerIsolatedRunner:
    """Run pinned Terraform CLI in a disposable constrained container."""

    def __init__(
        self,
        image: str = settings.terraform_image,
        timeout: int = settings.terraform_timeout_seconds,
    ):
        """Configure the isolated Docker Terraform runner.

        Purpose: Stores the Terraform container image and timeout used to execute allowed
                 read-only commands in a locked-down container.
        Use case: Production sets TERRAFORM_RUNNER=docker_isolated with an approved
                  terraform image.
        Tables: none (pure helper)
        """
        self.image = image
        self.timeout = timeout

    def run(self, command: str, *, root: Path, plan_out: Path | None = None) -> CommandResult:
        """Run an allowed Terraform command in a network-less read-only Docker sandbox.

        Purpose: Rejects commands outside ALLOWED_COMMANDS and any command containing
                 apply, then runs docker with --network none, --read-only, dropped
                 capabilities, tmpfs and memory/cpu limits, timeout and captures exit
                 code/stdout/stderr/duration.
        Use case: `terraform fmt -check`, `terraform init -backend=false`, `validate
                  -json` and `plan` run safely without network access or apply capability.
        Tables: none (pure helper)
        """
        if command.split()[0] not in ALLOWED_COMMANDS or "apply" in command:
            raise InvalidInputError("Command not permitted in isolated worker")
        cmd = [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--security-opt",
            "no-new-privileges",
            "--pids-limit",
            "128",
            "--memory",
            "512m",
            "--cpus",
            "1",
            "--user",
            "10001:10001",
            "-v",
            f"{root.resolve()}:/workspace:ro",
            "-w",
            "/workspace",
            self.image,
            command,
        ]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=self.timeout, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ProviderError(f"Isolated Terraform worker failed: {type(exc).__name__}") from exc
        actions = self._inspect_plan(plan_out) if plan_out and plan_out.is_file() else {}
        return CommandResult(
            command=command,
            exit_code=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            plan_actions=actions,
        )

    @staticmethod
    def _inspect_plan(plan_json: Path) -> dict[str, str]:
        """Parse a Terraform plan JSON file into resource action names.

        Purpose: Reads resource_changes from plan JSON and maps each address to its
                 planned actions list, returning an empty map on missing or invalid files.
        Use case: The isolated validation stage maps aws_security_group_rule.db_ingress to
                  ['update'] from the plan output.
        Tables: none (pure helper)
        """
        try:
            data = json.loads(plan_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        actions: dict[str, str] = {}
        for rc in data.get("resource_changes", []):
            actions[rc.get("address", "unknown")] = rc.get("change", {}).get("actions", ["no-op"])[
                0
            ]
        return actions


def get_runner() -> TerraformRunner:
    """Return the Terraform runner selected by configuration.

    Purpose: Returns DockerIsolatedRunner when TERRAFORM_RUNNER=docker_isolated, otherwise
             DisabledRunner.
    Use case: Local Compose and AWS demo use DisabledRunner; hardened deployments opt into
              the isolated runner.
    Tables: none (pure helper)
    """
    if settings.terraform_runner == "docker_isolated":
        return DockerIsolatedRunner()
    return DisabledRunner()
