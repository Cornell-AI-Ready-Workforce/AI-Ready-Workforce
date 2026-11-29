data "aws_availability_zones" "available" {
  state = "available"
}

data "http" "operator_ip" {
  count = var.public_alb_ingress_enabled || var.alb_ingress_cidrs != null ? 0 : 1
  url   = "https://checkip.amazonaws.com/"

  request_headers = {
    Accept = "text/plain"
  }
}

locals {
  name_prefix = "aiw-staging"
  azs         = slice(data.aws_availability_zones.available.names, 0, 2)

  public_subnets = {
    for index, az in local.azs : az => cidrsubnet(var.vpc_cidr, 8, index)
  }
  private_subnets = {
    for index, az in local.azs : az => cidrsubnet(var.vpc_cidr, 8, index + 2)
  }
  data_subnets = {
    for index, az in local.azs : az => cidrsubnet(var.vpc_cidr, 8, index + 4)
  }

  discovered_operator_ip = var.public_alb_ingress_enabled || var.alb_ingress_cidrs != null ? null : trimspace(
    data.http.operator_ip[0].response_body
  )
  alb_ingress_cidrs = var.public_alb_ingress_enabled ? toset(["0.0.0.0/0"]) : (
    var.alb_ingress_cidrs != null ? var.alb_ingress_cidrs : toset([
      "${local.discovered_operator_ip}/32",
    ])
  )
}

check "operator_ip_is_ipv4" {
  assert {
    condition = var.public_alb_ingress_enabled || var.alb_ingress_cidrs != null ? true : can(cidrnetmask(
      "${local.discovered_operator_ip}/32"
    ))
    error_message = "checkip.amazonaws.com did not return a valid IPv4 address; set alb_ingress_cidrs explicitly."
  }
}
