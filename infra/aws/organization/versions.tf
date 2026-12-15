terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

# Run from the management account. Organizations is a global service;
# the trail and its bucket live in eu-central-1.
provider "aws" {
  profile = "default"
  region  = "eu-central-1"

  default_tags {
    tags = {
      Project = "aml-triage"
    }
  }
}
