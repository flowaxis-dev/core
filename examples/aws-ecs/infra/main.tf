terraform {
  required_version = "= 1.11.8"
}

variable "artifact_digest" {
  type = string
}

output "artifact_digest" {
  value = var.artifact_digest
}
