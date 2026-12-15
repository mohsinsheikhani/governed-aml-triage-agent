terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.4"
    }
  }
}

# The aml-triage member account, reached from the management account's
# default profile through the role AWS Organizations created with the account.
provider "aws" {
  profile = "default"
  region  = "eu-central-1"

  assume_role {
    role_arn     = "arn:aws:iam::${var.account_id}:role/OrganizationAccountAccessRole"
    session_name = "terraform-aml-triage"
  }

  default_tags {
    tags = {
      Project = "aml-triage"
    }
  }
}
