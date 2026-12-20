locals {
  common_tags = [
    "project-agora",
    "environment-${var.environment}",
    "managed-by-terraform",
  ]
  participant_tags       = concat(local.common_tags, ["role-participant"])
  headscale_tags         = concat(local.common_tags, ["role-headscale"])
  infrastructure_enabled = var.enable_headscale || var.enable_participants
}

resource "digitalocean_vpc" "agora" {
  count    = local.infrastructure_enabled ? 1 : 0
  name     = "${var.project_name}-vpc"
  region   = var.region
  ip_range = var.vpc_ip_range
}

# Persistent private-network coordination server. Sized for a low-cost lab;
# production requires a highly available control plane, backups and monitoring.
resource "digitalocean_droplet" "headscale" {
  count      = var.enable_headscale ? 1 : 0
  name       = "${var.project_name}-headscale"
  image      = var.droplet_image
  size       = var.headscale_size
  region     = var.region
  ssh_keys   = var.ssh_key_fingerprints
  vpc_uuid   = digitalocean_vpc.agora[0].id
  tags       = local.headscale_tags
  monitoring = false
  backups    = false

  lifecycle {
    prevent_destroy = true
  }
}

# Ephemeral participant environments. Destroying these must never touch the
# persistent Headscale droplet above.
resource "digitalocean_droplet" "participant" {
  for_each   = var.enable_participants ? toset(var.participants) : toset([])
  name       = "${var.project_name}-${each.key}"
  image      = var.droplet_image
  size       = var.participant_size
  region     = var.region
  ssh_keys   = var.ssh_key_fingerprints
  vpc_uuid   = digitalocean_vpc.agora[0].id
  tags       = concat(local.participant_tags, ["participant-${each.key}"])
  monitoring = false
  backups    = false
}

resource "digitalocean_firewall" "headscale" {
  count = var.enable_headscale ? 1 : 0
  name  = "${var.project_name}-headscale"
  tags  = local.headscale_tags

  inbound_rule {
    protocol         = "tcp"
    port_range       = "22"
    source_addresses = var.admin_cidrs
  }
  inbound_rule {
    protocol         = "tcp"
    port_range       = "8080"
    source_addresses = distinct(concat(var.admin_cidrs, [var.vpc_ip_range]))
  }
  inbound_rule {
    protocol         = "udp"
    port_range       = "3478"
    source_addresses = distinct(concat(var.admin_cidrs, [var.vpc_ip_range]))
  }
  inbound_rule {
    protocol         = "icmp"
    source_addresses = distinct(concat(var.admin_cidrs, [var.vpc_ip_range]))
  }
  outbound_rule {
    protocol              = "tcp"
    port_range            = "1-65535"
    destination_addresses = ["0.0.0.0/0", "::/0"]
  }
  outbound_rule {
    protocol              = "udp"
    port_range            = "1-65535"
    destination_addresses = ["0.0.0.0/0", "::/0"]
  }
  outbound_rule {
    protocol              = "icmp"
    destination_addresses = ["0.0.0.0/0", "::/0"]
  }
}

# No public administrative RPC. Internal service ports are reachable only from
# the VPC or the operator allow-list.
resource "digitalocean_firewall" "participants" {
  count = var.enable_participants ? 1 : 0
  name  = "${var.project_name}-participants"
  tags  = local.participant_tags

  inbound_rule {
    protocol         = "tcp"
    port_range       = "22"
    source_addresses = distinct(concat(var.admin_cidrs, [var.vpc_ip_range]))
  }
  inbound_rule {
    protocol         = "tcp"
    port_range       = "8545-8548"
    source_addresses = [var.vpc_ip_range]
  }
  inbound_rule {
    protocol         = "tcp"
    port_range       = "30303"
    source_addresses = [var.vpc_ip_range]
  }
  inbound_rule {
    protocol         = "udp"
    port_range       = "30303"
    source_addresses = [var.vpc_ip_range]
  }
  inbound_rule {
    protocol         = "icmp"
    source_addresses = distinct(concat(var.admin_cidrs, [var.vpc_ip_range]))
  }
  outbound_rule {
    protocol              = "tcp"
    port_range            = "1-65535"
    destination_addresses = ["0.0.0.0/0", "::/0"]
  }
  outbound_rule {
    protocol              = "udp"
    port_range            = "1-65535"
    destination_addresses = ["0.0.0.0/0", "::/0"]
  }
  outbound_rule {
    protocol              = "icmp"
    destination_addresses = ["0.0.0.0/0", "::/0"]
  }
}
