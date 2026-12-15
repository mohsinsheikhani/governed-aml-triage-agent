# Repositories for our own images: the API, the agent's worker, the AgentCore Runtime agent (agentcore.tf), and init.
resource "aws_ecr_repository" "app" {
  for_each = toset(["aml-triage-api", "aml-triage-agent", "aml-triage-agent-runtime", "aml-triage-init"])

  name                 = each.key
  image_tag_mutability = "MUTABLE"
  force_delete         = true # destroy removes the images too

  image_scanning_configuration {
    scan_on_push = true
  }
}

# Keep the last 10 images in each repository.
resource "aws_ecr_lifecycle_policy" "app" {
  for_each   = aws_ecr_repository.app
  repository = each.value.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the last 10 images"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 10 }
      action       = { type = "expire" }
    }]
  })
}
