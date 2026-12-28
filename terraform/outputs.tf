output "instance_id" {
  description = "ID de la instancia EC2 creada"
  value       = aws_instance.rpa_worker.id
}

output "public_ip" {
  description = "IP pública de la instancia EC2 (usar en secret EC2_HOST de GitHub)"
  value       = aws_instance.rpa_worker.public_ip
}

output "dashboard_url" {
  description = "URL del Mini-Dashboard protegido"
  value       = "http://${aws_instance.rpa_worker.public_ip}:8000/"
}

output "health_ready_url" {
  description = "URL del endpoint de readiness"
  value       = "http://${aws_instance.rpa_worker.public_ip}:8000/health/ready"
}

output "rabbitmq_ui_url" {
  description = "URL de la consola web de RabbitMQ"
  value       = "http://${aws_instance.rpa_worker.public_ip}:15672/"
}

output "ssh_command" {
  description = "Comando SSH para conectarse a la instancia"
  value       = "ssh -i <RUTA_A_TU_LLAVE>.pem ubuntu@${aws_instance.rpa_worker.public_ip}"
}