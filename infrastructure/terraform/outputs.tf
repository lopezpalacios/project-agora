output "vpc_id" {
  value       = try(digitalocean_vpc.agora[0].id, null)
  description = "Private VPC for the staging lab, if enabled."
}

output "headscale_public_ip" {
  value       = try(digitalocean_droplet.headscale[0].ipv4_address, null)
  description = "Public IPv4 of Headscale, if enabled. Admin access remains restricted by admin_cidrs."
}

output "participant_ips" {
  value       = { for name, droplet in digitalocean_droplet.participant : name => droplet.ipv4_address }
  description = "Ephemeral participant public IPs, if enabled."
}

output "cost_control" {
  value       = "Defaults enable no resources. Droplet sizes and disabled backups/monitoring are chosen for a low-cost lab; check current DigitalOcean pricing before applying."
  description = "Cost-control reminder. No resource is created with default variable values."
}
