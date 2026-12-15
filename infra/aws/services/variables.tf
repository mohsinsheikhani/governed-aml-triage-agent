variable "account_id" {
  description = "The aml-triage member account ID, the same as in ../platform."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "account_id must be a 12-digit AWS account ID."
  }
}

variable "service_count" {
  description = "Tasks per long-running service. 0 on the first apply, so nothing starts before the databases exist (see the README). 1 after."
  type        = number
  default     = 1
}

variable "init_image_tag" {
  description = "Tag of the aml-triage-init image in ECR."
  type        = string
  default     = "latest"
}

variable "log_retention_days" {
  type    = number
  default = 14
}

variable "api_image_tag" {
  description = "Tag of the aml-triage-api image in ECR."
  type        = string
  default     = "latest"
}

variable "agent_image_tag" {
  description = "Tag of the aml-triage-agent image in ECR (the worker)."
  type        = string
  default     = "latest"
}

variable "runtime_image_tag" {
  description = "Tag of the aml-triage-agent-runtime image in ECR (the draft graph on AgentCore Runtime, ARM64)."
  type        = string
  default     = "latest"
}

variable "allowed_cidr" {
  description = "The only address that may call the API's load balancer, as a /32. Your public IP: curl -s https://checkip.amazonaws.com"
  type        = string

  validation {
    condition     = can(cidrhost(var.allowed_cidr, 0)) && endswith(var.allowed_cidr, "/32")
    error_message = "allowed_cidr must be one IPv4 address as a /32, for example 203.0.113.7/32."
  }
}
