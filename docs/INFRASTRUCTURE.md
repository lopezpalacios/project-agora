# Staging infrastructure blueprint

**Status:** **PROPOSED / UNVERIFIED / NOT APPLIED.** The Terraform, Headscale and Ansible definitions are present and have passed static validation, but no DigitalOcean resource was provisioned, no Headscale server was started and no Tailscale client was joined. Applying this blueprint incurs DigitalOcean charges and requires explicit approval.

## Files

| File | Purpose |
| --- | --- |
| [infrastructure/terraform/versions.tf](../infrastructure/terraform/versions.tf) | Terraform and DigitalOcean provider pin (provider 2.113.0) |
| [infrastructure/terraform/variables.tf](../infrastructure/terraform/variables.tf) | Region, CIDRs, keys, flags and validations |
| [infrastructure/terraform/main.tf](../infrastructure/terraform/main.tf) | VPC, persistent Headscale droplet, ephemeral participant droplets and firewalls |
| [infrastructure/terraform/outputs.tf](../infrastructure/terraform/outputs.tf) | IP addresses and cost-control reminder |
| [infrastructure/terraform/.terraform.lock.hcl](../infrastructure/terraform/.terraform.lock.hcl) | Multi-platform provider checksums |
| [infrastructure/headscale/config.example.yaml](../infrastructure/headscale/config.example.yaml) | Minimal reference config for Headscale v0.29.8 |
| [infrastructure/headscale/config.yaml.j2](../infrastructure/headscale/config.yaml.j2) | Ansible-rendered config |
| [infrastructure/headscale/compose.yaml](../infrastructure/headscale/compose.yaml) | Pinned Headscale container definition |
| [infrastructure/headscale/acl.hujson](../infrastructure/headscale/acl.hujson) | Synthetic network ACLs |
| [infrastructure/ansible/site.yml](../infrastructure/ansible/site.yml) | Docker, Headscale, Tailscale join and service deployment |
| [infrastructure/ansible/inventory.example.yml](../infrastructure/ansible/inventory.example.yml) | Inventory and variable example |

## Terraform design

### Safe defaults

`enable_headscale = false` and `enable_participants = false` by default. The VPC itself is also gated by `local.infrastructure_enabled`, so the default plan creates **zero resources**. A CI check runs `terraform plan` with the defaults and asserts that `resource_changes` is empty. This prevents a careless `apply` from creating billable infrastructure.

### Resources

When enabled:

- one DigitalOcean VPC (`10.116.0.0/20` by default);
- one persistent Headscale droplet (`s-1vcpu-1gb` default, monitoring/backups off);
- one ephemeral droplet per participant name (`s-2vcpu-4gb` default);
- separate firewalls by role tags.

Firewall rules:

- Headscale: SSH only from `admin_cidrs`; Headscale control port 8080 and STUN UDP 3478 only from `admin_cidrs` plus the VPC; no public admin RPC.
- Participants: SSH from `admin_cidrs` plus the VPC; internal service ports 8545–8548 and 30303 only from the VPC; no public admin RPC; all outbound for image pulls and package installation.

The Headscale droplet has `lifecycle { prevent_destroy = true }`. This is intentional: Headscale state and identity must remain persistent while ephemeral participant droplets are destroyed. Full teardown therefore needs a deliberate code/state operation, not a casual `terraform destroy`. Destroying participants is done by setting `enable_participants = false` while leaving `enable_headscale = true`.

### Inputs and outputs

Inputs include the DigitalOcean token (via environment/secret), region, Ubuntu image slug, VPC CIDR, SSH key fingerprints, admin CIDRs, enable flags, droplet sizes and participant names. The admin CIDR validation rejects `0.0.0.0/0` and `::/0`. The provider token and SSH key fingerprints must not be committed.

Outputs provide VPC ID, Headscale public IP and participant IPs. They are sufficient to build an Ansible inventory, but the current workflow uses an inventory stored as an environment secret rather than auto-generation.

### Cost

No cost is asserted here because DigitalOcean prices change. At the default sizes (one `s-1vcpu-1gb` persistent Headscale and four `s-2vcpu-4gb` ephemeral participants) this is a small but real monthly bill while running. Backups and monitoring are disabled for cost control. Applying the blueprint is a paid-cloud operation and must be approved.

### Provider and state

The provider is locked to 2.113.0 in `versions.tf` and `.terraform.lock.hcl` includes Linux and macOS hashes. The protected staging workflow uses a **DigitalOcean Spaces S3-compatible backend** generated at runtime (not committed) for remote Terraform state. That backend and its credentials are **unverified** in this build.

## Headscale design

Headscale v0.29.8 is the pinned image. The configuration is based on the v0.29.8 example but reduced to the fields this PoC needs:

- private key at `/var/lib/headscale/noise_private.key`;
- SQLite at `/var/lib/headscale/db.sqlite` with WAL;
- Tailscale address prefixes;
- embedded DERP disabled;
- policy in `/etc/headscale/acl.hujson`;
- MagicDNS with `agora.internal`.

The server URL is rendered from inventory. In the private staging VPC the blueprint may use HTTP on the private address; **TLS termination is required before exposing Headscale beyond an isolated private network**. There is no public admin RPC port. Embedded DERP is disabled, so direct WireGuard paths are expected inside the VPC; DERP/TLS/NAT-traversal design is not complete.

The current Headscale CLI flow would be approximately:

```bash
# On the Headscale host, after the container is healthy (not executed in this build):
docker exec agora-headscale headscale users create agora-ops
docker exec agora-headscale headscale preauthkeys create --user agora-ops --reusable --expiration 24h
```

The preauth key must be supplied to Ansible through a secret and must not be committed. The image is distroless; the binary is used directly. The exact CLI output/API may change between versions; generation of the key is not automated in the workflow yet. This is an UNVERIFIED operational step.

## Ansible design

The playbook has three plays:

1. **All hosts:** install base packages, Docker and Docker Compose, and start Docker.
2. **Headscale host:** create directories, render the config, install ACL and Compose files, and start Headscale.
3. **Participants:** install Tailscale from its official Ubuntu repository and join the tailnet with the login server, preauth key, hostname, advertised tag and `--accept-dns=false`.

The inventory example contains placeholder IPs and `REPLACE_WITH_HEADSCALE_PREAUTH_KEY`. The staging workflow passes inventory, SSH key and preauth key as GitHub environment secrets.

This playbook only installs the network/container base. It does **not** deploy the Paladin/Besu stack onto the participant droplets. Doing so would require choosing a Kubernetes distribution or container topology, persistent storage, chain DNS/certificates, resource sizing, backup and monitoring. That work is deliberately **PROPOSED and not included** as though it were finished. The local PoC uses OrbStack Kubernetes for the Paladin stack.

## Validation already performed

- `terraform fmt -check -recursive` passes.
- `terraform init -backend=false` and `terraform validate` pass.
- Default plan creates no resources.
- `.terraform.lock.hcl` includes Linux/macOS hashes.
- `ansible-playbook -i inventory.example.yml --syntax-check site.yml` passes.
- Headscale reference config and Compose YAML parse.

Not performed:

- `terraform apply` against DigitalOcean or Spaces backend;
- actual Headscale container boot with the rendered config;
- Tailscale/Headscale registration;
- Paladin deployment on the droplets;
- firewall or cost verification in a live account.

## Required approvals and credentials

A successful apply requires at least:

- a GitHub Environment named `staging` with required reviewers;
- environment/repository variables `STAGING_TF_STATE_BUCKET`, `STAGING_TF_STATE_REGION`, `STAGING_SSH_KEY_FINGERPRINTS`, `STAGING_ADMIN_CIDRS`;
- environment secrets `DIGITALOCEAN_TOKEN`, `STAGING_SPACES_ACCESS_KEY`, `STAGING_SPACES_SECRET_KEY`, `STAGING_ANSIBLE_INVENTORY`, `STAGING_ANSIBLE_SSH_KEY` and `HEADSCALE_PREAUTH_KEY` for the corresponding operations.

No such resource was created in this build. The local credential check was limited to Terraform syntax and a no-resource plan.
