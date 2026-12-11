# Manage high-availability

Region and rack controllers are the backbone of MAAS. By deploying multiple controllers, you automatically gain load-balancing and failover. This ensures that machine provisioning and API access continue even if one controller goes offline.

This page explains how to enable and manage HA for both rack and region controllers, as well as supporting services like PostgreSQL, DHCP, and the MAAS API.

To deploy HA MAAS automatically with Juju and Terraform instead of configuring each controller by hand, see [Charmed MAAS Terraform Deployment](/reference/configuration-guides/charmed-maas-terraform-deployment.md).

## Enable HA for rack controllers

Adding a second rack controller automatically enables HA.

```shell
sudo snap install maas
sudo maas init rack --maas-url $MAAS_URL --secret $SECRET
```

The `$SECRET` is stored at `/var/snap/maas/common/maas/secret`.

You can also follow the UI path: *Controllers* > *Add rack controller*.

## Manage rack controllers

Rack controllers manage networks and connected machines.

### List racks

```shell
maas $PROFILE rack-controllers read | grep hostname | cut -d '"' -f 4
```

Multiple racks are required for HA.

### Delete a rack controller

- UI: *Controllers* > select controller > *Delete*
- CLI:

  ```shell
  maas $PROFILE rack-controller delete $SYSTEM_ID
  ```

⚠️ If the controller participates in DHCP HA, disable DHCP HA first. If you don’t remove the software, a reboot will reinstate it.

### Move a rack controller

Moving between MAAS instances or versions is not supported and risks data loss. Instead:

1. Delete the old controller.

   ```shell
   maas $PROFILE rack-controller delete $SYSTEM_ID
   ```

2. Register a new one.

   ```shell
   sudo maas init rack --maas-url $NEW_MAAS_URL --secret $NEW_SECRET
   ```

### Common pitfalls

- Don’t move rack controllers between MAAS versions.
- Don’t connect a rack controller to multiple MAAS instances.

## Manage region controllers

Region controllers coordinate racks and present the API/UI.

To add a region controller, follow the [installation guide](/how-to-guides/get-started/install-maas.md) on a secondary host. Then configure it to use the primary PostgreSQL database.

### Enable HA PostgreSQL

All region controllers share the same PostgreSQL DB.

1. Allow the secondary API server:

   ```shell
   echo "host maasdb maas $SECONDARY_API_IP/32 md5" | sudo tee -a /etc/postgresql/9.5/main/pg_hba.conf
   sudo systemctl restart postgresql
   ```

2. Configure the secondary region controller to point to the primary PostgreSQL database by modifying its configuration.

### Boost region performance

Increase workers in `/var/snap/maas/current/regiond.conf`:

```yaml
num_workers: 8
```

Each worker requires 11 PostgreSQL connections. Recommended: one per CPU, max 8.

## Load balancing and HA for services

### BMC load balancing

Adding a second rack controller automatically balances BMC duties.

### DHCP HA

Rack controllers replicate DHCP leases. Example configuration:

```yaml
failover peer "failover-partner" {
     primary;
     address dhcp-primary.example.com;
     peer address dhcp-secondary.example.com;
     split 255;
}
failover peer "failover-partner" {
     secondary;
     address dhcp-secondary.example.com;
     peer address dhcp-primary.example.com;
}
```

Enable via:

- UI: *Subnets* > VLAN > *Reconfigure DHCP*
- CLI:

  ```shell
  vid=$(maas maas subnets read | jq -r '.[] | select(.cidr == "10.0.0.0/24") | .vlan.vid')
  fabric_id=$(maas maas fabrics read | jq -r '.[] | select(.name == "fabric-1") | .id')
  maas maas vlan update $fabric_id $vid primary_rack=$(hostname) dhcp_on=true
  ```

### Multiple region endpoints

Define endpoints manually in `/var/snap/maas/current/rackd.conf`:

```yaml
maas_url:
  - http://<ip1>:<port>/MAAS/
  - http://<ip2>:<port>/MAAS/
```

### Region controller HA

- Requires PostgreSQL HA.
- Each region controller may need 40 DB connections under load. Increase `max_connections` in PostgreSQL.

### Highly-available API with HAProxy

Install HAProxy:

```shell
sudo apt install haproxy
```

Configure `/etc/haproxy/haproxy.cfg`:

```yaml
frontend maas
    bind    *:80
    default_backend maas

backend maas
    balance source
    hash-type consistent
    server localhost localhost:5240 check
    server maas-api-1 $PRIMARY_API_SERVER_IP:5240 check
    server maas-api-2 $SECONDARY_API_SERVER_IP:5240 check
```

Restart HAProxy:

```shell
sudo systemctl restart haproxy
```

Use port 80 instead of 5240 for API/UI access.

`balance source` sends every request from the same client IP address to the same region controller. This matters, for example, for uploading custom images with the MAAS CLI (`boot-resources create`). The CLI sends the file in chunks, each as a separate request, and each region only tracks the chunks it receives itself. If the chunks of one upload reach different regions, no region ever receives the complete file. The image never finishes syncing, and the CLI still exits with status 0.

`hash-type consistent` is important for the same reason. Without it, HAProxy picks a server with a simple `hash % number_of_servers` calculation. When a region is added, removed, or fails a health check, that calculation changes for most clients, and an upload in progress is split across regions. With `hash-type consistent`, only the clients that were assigned to the affected region move to another one.

## Safety nets

- Always back up PostgreSQL before modifying configs.
- Never mix controller versions between instances.
- Plan database connection limits when scaling workers or regions.

## Next steps

- [About controllers](/explanation/controllers.md)
- [Charmed MAAS Terraform Deployment](/reference/configuration-guides/charmed-maas-terraform-deployment.md)
