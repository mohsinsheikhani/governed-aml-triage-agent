# Customer-managed key for decision data: the database, its master password
# secret and the decision archive. Every use shows up in CloudTrail.
resource "aws_kms_key" "decisions" {
  description             = "AML triage decision data (database and archive)"
  enable_key_rotation     = true
  deletion_window_in_days = 7
}

resource "aws_kms_alias" "decisions" {
  name          = "alias/aml-triage-decisions"
  target_key_id = aws_kms_key.decisions.key_id
}
