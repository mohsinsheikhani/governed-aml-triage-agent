variable "account_id" {
  description = "The aml-triage member account ID: the account_id output of ../organization."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "account_id must be a 12-digit AWS account ID."
  }
}

variable "vpc_cidr" {
  description = "Address range of the VPC. Split into two public and two private /20 subnets."
  type        = string
  default     = "10.0.0.0/16"
}

variable "lock_days" {
  description = "Object Lock retention in days for the decision archive. 1 for a demo. A real bank would keep 5 years (1825)."
  type        = number
  default     = 1
}
