"""Keep asking Oracle for the free Arm server until it has room ("Out of host capacity"), then print ubuntu@<IP>.

Runs on the laptop, which must stay on until it succeeds. Never asks for more than the Always Free limit.
Needs an Oracle API key in ~/.oci/config (SETUP.md, Part 11) and the oci package:
    uv pip install --python .venv/bin/python oci
    .venv/bin/python deploy/oracle-retry.py            # 2 OCPUs, 12 GB
    .venv/bin/python deploy/oracle-retry.py --ocpus 1 --memory 6
"""
import argparse
import random
import sys
import time
from pathlib import Path

FREE_OCPUS, FREE_GB = 2, 12  # Always Free A1 allowance since 2026-06-15
SHAPE = "VM.Standard.A1.Flex"


def retryable(e):
    """'No room right now' and rate limits are worth retrying; anything else is a real error."""
    status, msg = getattr(e, "status", None), str(getattr(e, "message", e)).lower()
    return status == 429 or "out of host capacity" in msg or (status == 500 and "capacity" in msg)


def launch_until_free(launch, ads, every, sleep=time.sleep, log=print):
    """Try each availability domain in turn until one launch works; returns what launch returned."""
    tries = 0
    while True:
        for ad in ads:
            tries += 1
            try:
                return launch(ad)
            except Exception as e:
                if not retryable(e):
                    raise
                log(f"{time.strftime('%H:%M:%S')}  try {tries}  {ad}: {getattr(e, 'message', e)}")
        sleep(every + random.uniform(0, 30))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ocpus", type=int, default=FREE_OCPUS)
    ap.add_argument("--memory", type=int, default=FREE_GB, help="GB")
    ap.add_argument("--every", type=int, default=120, help="seconds between rounds (default 120)")
    ap.add_argument("--ssh-key", default="~/.ssh/id_rsa.pub")
    a = ap.parse_args()
    if not (0 < a.ocpus <= FREE_OCPUS and 0 < a.memory <= FREE_GB):
        sys.exit(f"Refusing: the Always Free limit is {FREE_OCPUS} OCPUs and {FREE_GB} GB.")
    key = Path(a.ssh_key).expanduser().read_text().strip()

    import oci

    cfg = oci.config.from_file()
    tenancy = cfg["tenancy"]
    compute, net = oci.core.ComputeClient(cfg), oci.core.VirtualNetworkClient(cfg)
    every_page = oci.pagination.list_call_get_all_results

    live = [i for i in every_page(compute.list_instances, tenancy).data
            if i.shape == SHAPE and i.lifecycle_state not in ("TERMINATING", "TERMINATED")]
    if live:
        sys.exit(f"An Arm server already exists: {live[0].display_name} ({live[0].lifecycle_state}). Nothing to do.")
    subnets = [s for s in every_page(net.list_subnets, tenancy).data
               if s.lifecycle_state == "AVAILABLE" and not s.prohibit_public_ip_on_vnic and not s.availability_domain]
    if not subnets:
        sys.exit("No public network yet. In the Oracle console: Networking → Virtual cloud networks → Start VCN Wizard →\n"
                 "'Create VCN with Internet Connectivity' → Start VCN Wizard → keep the defaults → Create. Then run this again.")
    images = compute.list_images(tenancy, operating_system="Canonical Ubuntu", operating_system_version="24.04",
                                 shape=SHAPE, sort_by="TIMECREATED", sort_order="DESC").data
    if not images:
        sys.exit("Oracle lists no Ubuntu 24.04 image for the Arm shape.")
    ads = [d.name for d in oci.identity.IdentityClient(cfg).list_availability_domains(tenancy).data]

    m = oci.core.models
    details = dict(
        compartment_id=tenancy, display_name="autopilot", shape=SHAPE,
        shape_config=m.LaunchInstanceShapeConfigDetails(ocpus=a.ocpus, memory_in_gbs=a.memory),
        source_details=m.InstanceSourceViaImageDetails(image_id=images[0].id, boot_volume_size_in_gbs=150),
        create_vnic_details=m.CreateVnicDetails(subnet_id=subnets[0].id, assign_public_ip=True),
        metadata={"ssh_authorized_keys": key})

    def launch(ad):  # the SDK would otherwise retry "out of capacity" itself for minutes per call
        return compute.launch_instance(m.LaunchInstanceDetails(availability_domain=ad, **details),
                                       retry_strategy=oci.retry.NoneRetryStrategy()).data

    print(f"Asking for {a.ocpus} OCPUs / {a.memory} GB ({images[0].display_name}) in {', '.join(ads)}, "
          f"every ~{a.every}s. Leave it running; Ctrl+C stops it.")
    try:
        inst = launch_until_free(launch, ads, a.every)
    except KeyboardInterrupt:
        sys.exit("\nStopped. Nothing was created.")
    except Exception as e:
        sys.exit(f"Oracle refused: {getattr(e, 'message', e)}")
    print("Got one. Waiting for it to start...")
    inst = oci.wait_until(compute, compute.get_instance(inst.id), "lifecycle_state", "RUNNING",
                          max_wait_seconds=900).data
    vnic = compute.list_vnic_attachments(tenancy, instance_id=inst.id).data[0].vnic_id
    print(f"\nYour server is running: ubuntu@{net.get_vnic(vnic).data.public_ip}")


if __name__ == "__main__":
    main()
