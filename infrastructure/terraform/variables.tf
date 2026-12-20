variable "do_token" {
  description = "DigitalOcean API token. Provide via DIGITALOCEAN_TOKEN/TF_VAR_do_token; never commit it."
  type        = string
  sensitive   = true
}

variable "project_name" {
  description = "Prefix for all staging resource names."
  type        = string
  default     = "project-agora-staging"
  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,40}$", var.project_name))
    error_message = "project_name must be lowercase alphanumeric with hyphens."
  }
}

variable "environment" {
  description = "Deployment environment label."
  type        = string
  default     = "staging"
}

variable "region" {
  description = "DigitalOcean region."
  type        = string
  default     = "ams3"
}

variable "droplet_image" {
  description = "Pinned-ish Ubuntu image slug. DigitalOcean rotates image contents; record the resulting image ID in deployment evidence."
  type        = string
  default     = "ubuntu-24-04-x64"
}

variable "vpc_ip_range" {
  description = "Private VPC CIDR."
  type        = string
  default     = "10.116.0.0/20"
}

variable "ssh_key_fingerprints" {
  description = "DigitalOcean fingerprints of SSH keys allowed to connect to the staging droplets."
  type        = list(string)
  default     = []
  validation {
    condition     = !(var.enable_headscale || var.enable_participants) || length(var.ssh_key_fingerprints) > 0
    error_message = "Provide at least one SSH key fingerprint when creating staging resources."
  }
}

variable "admin_cidrs" {
  description = "Operator CIDR allow-list for SSH and private-network bootstrap. Do not use 0.0.0.0/0 or ::/0."
  type        = list(string)
  default     = []
  validation {
    condition = alltrue([
      for cidr in var.admin_cidrs : !contains(["0.0.0.0/0", "::/0"], cidr)
    ])
    error_message = "admin_cidrs must not contain 0.0.0.0/0 or ::/0."
  }
  validation {
    condition     = !(var.enable_headscale || var.enable_participants) || length(var.admin_cidrs) > 0
    error_message = "Provide admin_cidrs when creating staging resources."
  }
}

variable "enable_headscale" {
  description = "Create the persistent Headscale droplet. Default false so plans create no paid resources."
  type        = bool
  default     = false
}

variable "enable_participants" {
  description = "Create ephemeral participant droplets. Default false so plans create no paid resources."
  type        = bool
  default     = false
}

variable "headscale_size" {
  description = "Droplet size for the persistent coordination server."
  type        = string
  default     = "s-1vcpu-1gb"
}

variable "participant_size" {
  description = "Droplet size for ephemeral participant environments."
  type        = string
  default     = "s-2vcpu-4gb"
}

variable "participants" {
  description = "Logical participant names for ephemeral Droplets."
  type        = list(string)
  default     = ["eur-bc", "usd-bc", "chf-bc", "corporate-treasury"]
}
