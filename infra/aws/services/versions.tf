terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

# Same account and role as ../platform.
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

# The platform stack's outputs: VPC, subnets, database, security groups.
data "terraform_remote_state" "platform" {
  backend = "local"
  config = {
    path = "${path.module}/../platform/terraform.tfstate"
  }
}

locals {
  platform = data.terraform_remote_state.platform.outputs
  region   = "eu-central-1"
}
