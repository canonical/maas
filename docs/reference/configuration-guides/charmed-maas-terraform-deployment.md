# Charmed MAAS Terraform Deployment

[`charmed-maas-terraform-deployment`](https://github.com/canonical/charmed-maas-terraform-deployment) is the standard way to deploy MAAS regions in production at any scale. It also simplifies day-2 operations such as upgrades, backups and restores.

To achieve this, the solution deploys Charmed MAAS using [Juju](https://canonical.com/juju), along with other charmed applications to provide a high availability setup. The deployment is made repeatable and reliable using [Terraform](https://developer.hashicorp.com/terraform) modules, and can be orchestrated using [Terragrunt](https://terragrunt.com/) Units and Stacks to manage dependencies between modules.

With just a few commands, you can go from a bare LXD-based cloud to a deployed and configured MAAS cluster, with all the benefits that come with infrastructure-as-code.

## Overview

The deployment is split into three Terraform modules, applied in order. Each module handles one stage, and you supply only its input variables.

| Stage | Module | Purpose |
|:---|:---|:---|
| 1 | [`terraform-juju-controller`](https://github.com/juju/terraform-juju-controller) | Optional. Bootstraps the Juju controller onto the cloud. Provided by the Juju project; skip it if you already have a controller. |
| 2 | `maas-deploy` | Creates a Juju model (or reuses an existing one through `model_uuid`), then deploys and relates the MAAS region, PostgreSQL, and supporting charmed applications such as HAProxy, Keepalived, and S3 integrators. |
| 3 | `maas-config` | Performs the initial MAAS configuration through the [MAAS Terraform provider](/reference/configuration-guides/terraform.md): boot sources and image selections, MAAS settings, package repositories, tags, domains and DNS records, and node scripts. |

The repository provides a generic Terragrunt unit for each MAAS module, and example stacks that run all three of them in order. Each module's outputs feed the next: the Juju controller to `maas-deploy`, then the MAAS API URL and key to `maas-config`.

## Architecture

This diagram illustrates the most complete system architecture achievable when all Terraform modules are deployed and optional features are enabled. Depending on your configuration, some components may be omitted. Distinct Juju applications are represented with colored markers (🟡🔵🟣🟢🟠) on each unit.

```{mermaid}
flowchart TB
  %% Terraform module colors
  classDef tfBootstrap fill:#4CAF50,stroke:#2E7D32
  classDef tfDeploy fill:#2196F3,stroke:#1565C0
  classDef tfConfig fill:#F44336,stroke:#C62828

  %% Group outlines matching module colors
  classDef bootstrapManaged stroke:#4CAF50,stroke-width:2px
  classDef deployManaged stroke:#2196F3,stroke-width:2px
  classDef configManaged stroke:#F44336,stroke-width:2px

  %% LXD Cloud
  subgraph CLOUD["☁️ Cloud"]
    direction TB

    %% Juju Controller
    subgraph CTRL["Container"]
      JC["Juju controller"]
    end

    %% MAAS Model
    subgraph MODEL["Juju model - &quotmaas&quot"]
      %% HAProxy dedicated containers
      subgraph HAPROXY_CONTAINERS["HAProxy containers"]
        subgraph HAPROXY_H0["Container-1"]
          direction TB
          HA0["🟢 haproxy/0"]
          KA0["🟠 keepalived/0"]
          HA0 ~~~ KA0
        end
        subgraph HAPROXY_H1["Container-2"]
          direction TB
          HA1["🟢 haproxy/1"]
          KA1["🟠 keepalived/1"]
          HA1 ~~~ KA1
        end
        subgraph HAPROXY_H2["Container-3"]
          direction TB
          HA2["🟢 haproxy/2"]
          KA2["🟠 keepalived/2"]
          HA2 ~~~ KA2
        end
        %% Force horizontal layout
        HAPROXY_H0 ~~~ HAPROXY_H1 ~~~ HAPROXY_H2
      end

      %% MAAS co-located machines
      subgraph MAAS_MACHINES["MAAS machines"]
         subgraph MAAS_M0["VM-3"]

          R0["🟣 maas-region/0"]
        end
        subgraph MAAS_M1["VM-4"]

          R1["🟣 maas-region/1"]
        end
        subgraph MAAS_M2["VM-5"]

          R2["🟣 maas-region/2"]
        end
        %% Force horizontal layout
        MAAS_M0 ~~~ MAAS_M1 ~~~ MAAS_M2
      end

      %% PostgreSQL dedicated machines
      subgraph PG_MACHINES["PostgreSQL machines"]
         subgraph PG_M0["VM-0"]
           PG0["🔵 postgresql/0"]
        end
        subgraph PG_M1["VM-1"]
          PG1["🔵 postgresql/1"]
        end
        subgraph PG_M2["VM-2"]
          PG2["🔵 postgresql/2"]
        end
        %% Force horizontal layout
        PG_M0 ~~~ PG_M1 ~~~ PG_M2
      end

      %% Force vertical group layout
      HAPROXY_CONTAINERS ~~~ MAAS_MACHINES ~~~ PG_MACHINES
      PG_MACHINES ~~~ BACKUP_M0

      %% Backup container

      subgraph BACKUP_M0["Container"]
        S3_PG["🟡 s3-integrator-postgresql/0"]
        S3_MAAS["🟡 s3-integrator-maas/0"]
      end
    end
  end

  %% Terraform modules (top level)
  TF1(["Module: terraform-juju-controller"])
  TF2(["Module: maas-deploy"])
  TF3(["Module: maas-config"])

  %% External S3 Storage
  S3_BUCKET_PG[("S3 Bucket<br/>Path: /postgresql")]
  S3_BUCKET_MAAS[("S3 Bucket<br/>Path: /maas")]

  %% Terraform module relationships
  TF1 -.->|creates| CTRL
  TF2 -.->|creates| MODEL
  TF3 -.->|configures| MAAS_MACHINES

  %% S3 storage connections
  S3_PG ==> S3_BUCKET_PG
  S3_MAAS ==>S3_BUCKET_MAAS

  %% Terraform modules
  class TF1 tfBootstrap
  class TF2 tfDeploy
  class TF3 tfConfig

  %% Module managed groups
  class CTRL bootstrapManaged
  class MODEL deployManaged
  class MAAS_MACHINES configManaged
```

- **Cloud**: required for the deployment.  It provides the infrastructure that Juju deploys onto. Juju provisions LXD containers and virtual machines as Juju machines, then deploys the charmed applications into them. The modules are developed and tested on LXD clouds, but Juju [supports other clouds](https://documentation.ubuntu.com/juju/3.6/reference/cloud/).
- **Juju controller**: manages the lifecycle of the deployed charmed applications ([learn more](https://documentation.ubuntu.com/juju/3.6/reference/controller/)).
- **MAAS region**: the MAAS snap deployed as a charm ([`maas-region`](https://charmhub.io/maas-region)). It can be initialized as region+rack or region only mode. In region-only mode, rack controllers are outside the scope of this deployment; see [How to enroll rack controllers](https://github.com/canonical/charmed-maas-terraform-deployment/blob/main/docs/How-to%20guides/how_to_enroll_rack_controllers.md).
- **PostgreSQL**: provides the database to the maas-region units ([Charmed PostgreSQL](https://canonical-charmed-postgresql.readthedocs-hosted.com/16/)).
- **HAProxy and Keepalived**: HAProxy ([`haproxy`](https://charmhub.io/haproxy)) load-balances the MAAS API across the region units. Keepalived ([`keepalived`](https://charmhub.io/keepalived)) is a subordinate charm that manages an optional virtual IP address.
- **S3 integrators**: connect the MAAS and PostgreSQL charms to S3 storage for backups ([`s3-integrator`](https://charmhub.io/s3-integrator)).

## Get started 

To get started deploying Charmed MAAS with Terraform and Terragrunt, refer to the examples provided in the [`charmed-maas-terraform-deployment` repository](https://github.com/canonical/charmed-maas-terraform-deployment/). You can find prerequisites, tutorials and how-to guides there.
