## Summary

<!-- What changed and why? Link the issue/milestone. -->

## Verification

- [ ] `./scripts/test/all.sh` passes (or explain why not)
- [ ] Ruff lint and format checks pass
- [ ] ShellCheck passes
- [ ] Nix checks/tests run where available
- [ ] Relevant real-chain or evidence checks run (include evidence paths)
- [ ] No secrets, real customer data or real funds introduced

## Evidence

<!-- Test counts, command output summary, evidence files, screenshots/links. Do not paste credentials. -->

## Financial and legal boundaries

- [ ] I have not represented simulated accounting as real banking, chain atomicity as legal finality, or the PoC as production-ready.
- [ ] Any new limitation is documented in docs/BUILD_STATUS.md and docs/RISKS.md.

## Operations / approvals

- [ ] This change does not create or modify paid cloud resources.
- [ ] If it affects staging or production operations, the approval/environment path is documented and protected.

## Checklist

- [ ] Branch is not `main` and no force-push was used.
- [ ] Docs updated (architecture, financial model, finality, security, decisions, risks, CI, testing) where relevant.
- [ ] Release/version implications considered.
