# Shim MokManager Warm-Reboot EC Latch (3/3 Reproducer & Fix)

## Summary

Across **3 out of 3** identical NVIDIA DGX Spark Founders Edition (`P4242`) machines running BIOS `5.36_0ACUM028`, EC `3.13.7`, SoC `2.158.15`, and Ubuntu `7.0.0-1025-nvidia` (Secure Boot enabled), performing a **warm reboot immediately out of UEFI Shim MokManager** after enrolling a new Machine Owner Key (MOK) leaves the Embedded Controller (EC) FF-A/ACPI mailbox in a latched error state.

A **clean shutdown (`sudo poweroff`) followed by a 60-second AC power unplug** deterministically resets the EC on all 3 units, after which normal operation and subsequent Linux reboots work cleanly.

## Exact Reproduction Sequence

1. Start from a healthy DGX Spark (`rtc0` ticking normally, stock ACPI fans reporting ~2,100 to 2,300 RPM, `arm-ffa-17` bound to `nvidia-ffa-ec`).
2. Queue a new MOK with `sudo mokutil --import MOK.der` and reboot with HDMI monitor + USB keyboard attached.
3. In the blue UEFI Shim MokManager screen, select **Enroll MOK -> Continue -> Yes**, enter the one-time password, and select **Reboot**.
4. Observe the Linux boot immediately following MokManager's warm reboot.

## Diagnostic Signature (Observed on 3/3 Units)

Even before any out-of-tree fan module is loaded (or when `spark-fan-module.service` runs at boot):

```text
cat /sys/class/rtc/rtc0/date /sys/class/rtc/rtc0/time
-> cat: /sys/class/rtc/rtc0/date: Input/output error
-> cat: /sys/class/rtc/rtc0/time: Input/output error

cat /sys/class/hwmon/hwmon*/fan*_input
-> 0
-> 0

# dgx_spark_fan fails safely during preflight tach/status readback:
-> modprobe: ERROR: could not insert 'dgx_spark_fan': Remote I/O error (-EREMOTEIO / errno 5)

# Meanwhile arm-ffa-17 remains bound to nvidia-ffa-ec and MOK is confirmed enrolled:
mokutil --list-enrolled -> shows newly enrolled MOK
```

Crucially, this occurs **even on stock Ubuntu services** (`rtc0` and stock ACPI `hwmon` fan telemetry both fail immediately on boot), proving the latch originates in the UEFI/MokManager -> EC warm-reset transition rather than in `dgx_spark_fan`.

## Deterministic Resolution

1. Run:
   ```bash
   sudo poweroff
   ```
2. Wait ~10 seconds for the chassis to power off completely, then **unplug the AC power cable for 60 seconds** so EC standby rails fully discharge.
3. Plug AC power back in and power on the Spark.

## Verified Post-Drain Result (3/3 Units)

Immediately on cold boot after the 60-second AC drain:
- `/sys/class/rtc/rtc0/{date,time}` ticks normally.
- Stock ACPI `hwmon` fan inputs report normal baseline RPMs (~2,110 to 2,305 RPM).
- `spark-fan-module.service` and `spark-fan.service` auto-start cleanly (`active/enabled`) with `0` errors.
- Subsequent normal OS-level operations (`systemctl restart`, DKMS upgrades, and non-MokManager reboots) do not trigger the latch.
