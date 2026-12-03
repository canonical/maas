# Terraform

[Terraform](https://www.terraform.io/) lets you describe MAAS infrastructure, such as fabrics, subnets, IP ranges and tags, as code. Keeping that configuration in version control makes your MAAS infrastructure reviewable, repeatable across MAAS instances, and easy to roll back.

To manage MAAS with Terraform, use the [MAAS Terraform provider](https://github.com/canonical/terraform-provider-maas), which also hosts the source code, examples and issue tracker. This guide shows a complete example configuration. For the full list of resources and data sources, their arguments, and their attributes, see the [provider documentation](https://registry.terraform.io/providers/canonical/maas/latest/docs).

To deploy and configure high availability Charmed MAAS with Terraform, see [Charmed MAAS Terraform Deployment](/reference/configuration-guides/charmed-maas-terraform-deployment.md).

## Example configuration

The following configuration connects to MAAS, creates a fabric, a subnet, a reserved IP range and a tag, and lists the machines MAAS knows about.

```terraform
terraform {
  required_providers {
    maas = {
      source  = "canonical/maas"
      version = "~> 2.10"
    }
  }
}

# Credentials can also come from the MAAS_API_URL and MAAS_API_KEY environment variables.
provider "maas" {
  api_url = "http://<maas-host>:5240/MAAS"
  api_key = "<api-key>"
}

# Create a fabric. MAAS automatically adds an untagged VLAN (VID 0) to it.
resource "maas_fabric" "demo" {
  name = "demo-fabric"
}

# Data source: look up the untagged VLAN that MAAS created on the new fabric.
data "maas_vlan" "untagged" {
  fabric = maas_fabric.demo.id
  vlan   = 0
}

# Create a subnet on that VLAN.
resource "maas_subnet" "demo" {
  name       = "demo-subnet"
  cidr       = "10.90.0.0/24"
  fabric     = maas_fabric.demo.id
  vlan       = data.maas_vlan.untagged.vlan
  gateway_ip = "10.90.0.1"
}

# Reserve part of the subnet so MAAS never assigns those addresses.
resource "maas_subnet_ip_range" "reserved" {
  subnet   = maas_subnet.demo.id
  type     = "reserved"
  start_ip = "10.90.0.1"
  end_ip   = "10.90.0.19"
  comment  = "Reserved for network infrastructure"
}

# Create a tag that can be applied to machines.
resource "maas_tag" "demo" {
  name    = "demo"
  comment = "Machines managed by Terraform"
}

# Data source: list every machine MAAS knows about.
data "maas_machines" "all" {}

output "machine_hostnames" {
  value = [for m in data.maas_machines.all.machines : m.hostname]
}
```

## Provider configuration

Replace the placeholders in the `provider` block with values for your MAAS installation:

- `api_url`: the URL of your MAAS API, in the form `http://<maas-host>:5240/MAAS`, where `<maas-host>` is the IP address or hostname of a region controller.
- `api_key`: a MAAS API key for the user Terraform acts as. Generate or retrieve one with `sudo maas apikey --username <username>` on a region controller, or from the MAAS UI.

Instead of setting these in the configuration, you can supply them through the `MAAS_API_URL` and `MAAS_API_KEY` environment variables. This keeps the API key out of version control.

## Resources and data sources

The example uses both kinds of provider objects:

- **Resources** (`resource` blocks), such as `maas_fabric`, `maas_subnet`, `maas_subnet_ip_range` and `maas_tag`, create and manage MAAS objects. Terraform creates, updates and deletes them to match your configuration.
- **Data sources** (`data` blocks), such as `maas_vlan` and `maas_machines`, read existing MAAS objects without managing them.
