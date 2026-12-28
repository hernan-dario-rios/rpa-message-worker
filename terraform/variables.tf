variable "aws_region" {
  description = "Región de AWS donde se desplegará la instancia EC2"
  type        = string
  default     = "us-east-2"
}

variable "project_name" {
  description = "Nombre base para etiquetar los recursos en AWS"
  type        = string
  default     = "rpa-message-worker"
}

variable "instance_type" {
  description = "Tipo de instancia EC2 (t3.micro o t2.micro recomendados para la prueba)"
  type        = string
  default     = "t3.micro"
}

variable "key_name" {
  description = "Nombre del Key Pair (.pem) ya creado en AWS EC2 para acceso SSH"
  type        = string
}

variable "ssh_cidr_blocks" {
  description = "Rangos IP permitidos para SSH (0.0.0.0/0 permite GitHub Actions durante la prueba)"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "dashboard_cidr_blocks" {
  description = "Rangos IP permitidos para el Mini-Dashboard y Health Checks (puerto 8000)"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "rabbitmq_ui_cidr_blocks" {
  description = "Rangos IP permitidos para la consola web de RabbitMQ (puerto 15672)"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}