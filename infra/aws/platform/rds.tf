# Postgres 16 (pgvector is available as an extension), smallest size that works:
# 2 vCPU burstable, 1 GB RAM, 20 GB, one AZ. Private subnets only: reach it
# through the bastion (see bastion.tf) or from the export Lambda.

resource "aws_db_subnet_group" "main" {
  name       = "aml-triage"
  subnet_ids = aws_subnet.private[*].id
}

resource "aws_security_group" "db" {
  name        = "aml-triage-db"
  description = "Postgres: only the bastion and the export Lambda"
  vpc_id      = aws_vpc.main.id
}

resource "aws_vpc_security_group_ingress_rule" "db_from_bastion" {
  security_group_id            = aws_security_group.db.id
  description                  = "Bastion (Session Manager port forwarding)"
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  referenced_security_group_id = aws_security_group.bastion.id
}

resource "aws_vpc_security_group_ingress_rule" "db_from_export" {
  security_group_id            = aws_security_group.db.id
  description                  = "Daily export Lambda"
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  referenced_security_group_id = aws_security_group.export.id
}

resource "aws_db_instance" "main" {
  identifier     = "aml-triage"
  engine         = "postgres"
  engine_version = "16"
  instance_class = "db.t4g.micro"

  allocated_storage = 20
  storage_type      = "gp3"
  storage_encrypted = true
  kms_key_id        = aws_kms_key.decisions.arn

  db_name  = "aml"
  username = "aml"

  # RDS creates the master password and keeps it in Secrets Manager, encrypted
  # with our key. It never appears in Terraform state or outputs.
  manage_master_user_password   = true
  master_user_secret_kms_key_id = aws_kms_key.decisions.key_id

  iam_database_authentication_enabled = true
  publicly_accessible                 = false
  db_subnet_group_name                = aws_db_subnet_group.main.name
  vpc_security_group_ids              = [aws_security_group.db.id]

  multi_az                = false
  backup_retention_period = 1
  skip_final_snapshot     = true
  deletion_protection     = false
  apply_immediately       = true
}
