// SPDX-License-Identifier: GPL-2.0-only
/*
 * DGX Spark EC 3.13.7 leased temperature-policy fan controller for Linux 7.0.0-1025+.
 *
 * Adapted from the GPL-2.0-only dgx_spark_fan v0.4.1 driver (dgx-spark-fan-control-suite /
 * spark_chill) using the non-binding FF-A lookup + faux_device pattern established for
 * kernel 7.0.0-1025+ (where built-in nvidia-ffa-ec owns arm-ffa-17 with
 * suppress_bind_attrs = true).
 *
 * - Leaves nvidia-ffa-ec bound and untouched on arm-ffa-17.
 * - Exposes sysfs under /sys/devices/faux/dgx_spark_fan/.
 * - Supports read_only=1 for zero-write live telemetry verification.
 * - Automatically restores native EC physical sensing (policy=0) on lease expiry,
 *   module unload, or system reboot.
 * - Zero CPU/GPU clock, voltage, flash, or arbitrary-address interfaces.
 */
#include <linux/arm_ffa.h>
#include <linux/capability.h>
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/device/bus.h>
#include <linux/device/faux.h>
#include <linux/dmi.h>
#include <linux/errno.h>
#include <linux/jiffies.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/notifier.h>
#include <linux/reboot.h>
#include <linux/slab.h>
#include <linux/string.h>
#include <linux/sysfs.h>
#if __has_include(<linux/unaligned.h>)
#include <linux/unaligned.h>
#else
#include <asm/unaligned.h>
#endif
#include <linux/uuid.h>
#include <linux/workqueue.h>

#define TB_DRV_NAME "dgx_spark_fan"
#define TB_NVIDIA_OWNER "nvidia-ffa-ec"
#define TB_PERIOD msecs_to_jiffies(500)
#define TB_RESTORE_PERIOD msecs_to_jiffies(2000)
#define TB_FULL_C 101U
#define TB_STATUS 0x06000504U
#define TB_INPUT 0x06000800U
#define TB_TACH 0x06000704U
#define TB_RTC 0x06000788U
#define TB_NATIVE 0x06000790U
#define TB_DUTY 0x06000710U
#define TB_RPC_ATTEMPTS 6U
#define TB_SEND_ATTEMPTS 5U
#define TB_MIN_LEASE_SEC 5U
#define TB_MAX_LEASE_SEC 60U

enum tb_stage {
	TB_NONE, TB_OWNER, TB_CANARY, TB_NATIVE_GUARD, TB_PRE_IDLE,
	TB_FRAME_WRITE, TB_FRAME_READBACK, TB_POST_IDLE, TB_DOORBELL,
	TB_COMPLETION,
};

static const uuid_t tb_oem = UUID_INIT(0x884a63a0, 0x3285, 0x4120,
	0x83, 0xaa, 0xee, 0xc0, 0x08, 0xa0, 0xa5, 0x46);
static const uuid_t tb_packet = UUID_INIT(0x78b04d80, 0xd21d, 0x4986,
	0x8a, 0xcb, 0x46, 0x7b, 0x60, 0x24, 0x7a, 0xc5);

struct tb_data {
	struct ffa_device *oem, *packet;
	struct faux_device *faux;
	struct mutex lock;
	struct delayed_work tick;
	struct notifier_block reboot;
	unsigned long deadline;
	unsigned long lease_jiffies;
	u16 base_rpm[2], rpm[2];
	unsigned int policy_deci_c, sent, skipped, restore_tries;
	bool active, changed, removing;
	int last_error, restore_error;
	unsigned int rpc_busy_retries, send_retries, recovered_sends;
	unsigned int readback_conflicts, native_conflicts, consecutive_busy;
	int last_retry_error;
	enum tb_stage stage, last_retry_stage;
	u8 conflict_frame[8], conflict_native[4];
	u8 mailbox, readback[8], write_reply[8], native_baseline[4];
};

static struct tb_data *tb_state;

static char *expected_serial;
static char *expected_bios;
static char *expected_uuid;
static bool read_only;
static unsigned int lease_sec = 10;
static bool auto_renew = true;

module_param(expected_serial, charp, 0400);
MODULE_PARM_DESC(expected_serial, "Required local DMI product serial");
module_param(expected_bios, charp, 0400);
MODULE_PARM_DESC(expected_bios, "Required local DMI BIOS version");
module_param(expected_uuid, charp, 0400);
MODULE_PARM_DESC(expected_uuid, "Required local DMI product UUID");
module_param(read_only, bool, 0444);
MODULE_PARM_DESC(read_only, "Disable all EC policy writes (telemetry verification mode)");
module_param(lease_sec, uint, 0444);
MODULE_PARM_DESC(lease_sec, "Auto-clear lease timeout in seconds (5..60, default 10)");
module_param(auto_renew, bool, 0444);
MODULE_PARM_DESC(auto_renew, "Refresh active policy every 500 ms until lease expiry (default true)");

static bool tb_platform(void)
{
	const char *u = dmi_get_system_info(DMI_PRODUCT_UUID);

	return expected_serial && *expected_serial &&
		expected_uuid && *expected_uuid &&
		expected_bios && *expected_bios &&
		dmi_match(DMI_SYS_VENDOR, "NVIDIA") &&
		dmi_match(DMI_PRODUCT_NAME, "NVIDIA_DGX_Spark") &&
		dmi_match(DMI_BOARD_NAME, "P4242") &&
		dmi_match(DMI_BIOS_VERSION, expected_bios) &&
		dmi_match(DMI_PRODUCT_SERIAL, expected_serial) &&
		u && !strcasecmp(u, expected_uuid);
}

static bool tb_service(struct ffa_device *f)
{
	return f && f->ops && f->ops->info_ops && f->ops->msg_ops &&
		f->ops->info_ops->api_version_get &&
		f->ops->info_ops->api_version_get() == FFA_VERSION_1_2 &&
		f->ops->msg_ops->sync_send_receive2 && !f->mode_32bit &&
		f->vm_id == 0x8003 && f->properties == 0x0109;
}

static int tb_match(struct device *dev, const void *id)
{
	return uuid_equal(&to_ffa_dev(dev)->uuid, id);
}

/*
 * Permit only unbound or stock built-in nvidia-ffa-ec on arm-ffa-17.
 * Refuse if any third-party driver has bound the device.
 */
static int tb_check_owner(struct tb_data *d, char *owner_out, size_t owner_len)
{
	char name[32] = "(none)";
	bool bound;

	device_lock(&d->oem->dev);
	bound = d->oem->dev.driver != NULL;
	if (bound)
		strscpy(name, d->oem->dev.driver->name, sizeof(name));
	device_unlock(&d->oem->dev);

	if (owner_out && owner_len)
		strscpy(owner_out, name, owner_len);

	if (!bound || !strcmp(name, TB_NVIDIA_OWNER))
		return 0;

	return -EBUSY;
}

static int tb_rpc(struct tb_data *d, struct ffa_send_direct_data2 *m)
{
	struct ffa_send_direct_data2 request = *m;
	unsigned int i;
	int ret = 0;

	for (i = 0; i < TB_RPC_ATTEMPTS; i++) {
		*m = request;
		ret = d->oem->ops->msg_ops->sync_send_receive2(d->oem, m);
		if (ret != -EBUSY && ret != -EAGAIN)
			return ret;
		d->rpc_busy_retries++;
		if (i + 1 < TB_RPC_ATTEMPTS)
			usleep_range(3000, 6000);
	}
	return ret;
}

static int tb_read(struct tb_data *d, u32 addr, unsigned int n, u8 *out)
{
	struct ffa_send_direct_data2 m = { 0 };
	u8 *b = (u8 *)m.data;
	int ret;

	if (!((addr == TB_STATUS && n == 1) || (addr == TB_INPUT && n == 8) ||
	      (addr == TB_TACH && n == 4) || (addr == TB_RTC && n == 6) ||
	      (addr == TB_NATIVE && n == 4) || (addr == TB_DUTY && n == 3)))
		return -EPERM;

	b[0] = 12;
	put_unaligned_le32(addr, b + 1);
	put_unaligned_le32(n, b + 5);
	ret = tb_rpc(d, &m);
	if (!ret)
		memcpy(out, b, n);
	return ret;
}

static int tb_canary(struct tb_data *d)
{
	const u8 maxima[] = { 59, 59, 23, 31, 12, 99 };
	u8 v[6];
	unsigned int i;
	int ret = tb_read(d, TB_RTC, 6, v);

	if (ret)
		return ret;
	for (i = 0; i < ARRAY_SIZE(v); i++)
		if ((v[i] & 15) > 9 || (v[i] >> 4) > 9 ||
		    (v[i] >> 4) * 10 + (v[i] & 15) > maxima[i])
			return -EBADMSG;
	return v[3] && v[4] ? 0 : -EBADMSG;
}

static int tb_idle(struct tb_data *d, bool wait)
{
	unsigned int i;
	int ret;

	for (i = 0; i < (wait ? 100 : 1); i++) {
		ret = tb_read(d, TB_STATUS, 1, &d->mailbox);
		if (ret)
			return ret;
		if (!(d->mailbox & 3))
			return 0;
		if (wait)
			msleep(5);
	}
	return wait ? -ETIMEDOUT : -EBUSY;
}

static int tb_tach(struct tb_data *d)
{
	u8 v[4];
	int ret = tb_read(d, TB_TACH, 4, v);

	if (ret)
		return ret;
	d->rpm[0] = get_unaligned_le16(v);
	d->rpm[1] = get_unaligned_le16(v + 2);
	return d->rpm[0] >= 500 && d->rpm[0] <= 6000 &&
		d->rpm[1] >= 500 && d->rpm[1] <= 6000 ? 0 : -EBADMSG;
}

static int tb_send_once(struct tb_data *d, unsigned int policy_deci_c)
{
	struct ffa_send_direct_data2 m = { 0 };
	u8 frame[8] = { 0x10 }, native[4], *b = (u8 *)m.data;
	int ret;

	if (read_only)
		return -EROFS;
	if (policy_deci_c && (policy_deci_c < 300U || policy_deci_c > 1700U))
		return -ERANGE;

	d->stage = TB_OWNER;
	ret = tb_check_owner(d, NULL, 0);
	if (ret)
		return ret;

	d->stage = TB_CANARY;
	ret = tb_canary(d);
	if (ret)
		return ret;

	if (policy_deci_c) {
		d->stage = TB_NATIVE_GUARD;
		ret = tb_read(d, TB_NATIVE, 4, native);
		if (ret)
			return ret;
		if (memcmp(native, d->native_baseline, 4)) {
			d->native_conflicts++;
			memcpy(d->conflict_native, native, sizeof(native));
			return -ESTALE;
		}
	}

	d->stage = TB_PRE_IDLE;
	ret = tb_idle(d, false);
	if (ret)
		return ret;

	if (policy_deci_c)
		put_unaligned_le32(2730U + policy_deci_c, frame + 4);

	b[0] = 11;
	put_unaligned_le32(TB_INPUT, b + 1);
	put_unaligned_le32(sizeof(frame), b + 5);
	memcpy(b + 9, frame, sizeof(frame));
	d->stage = TB_FRAME_WRITE;
	ret = tb_rpc(d, &m);
	if (ret)
		return ret;

	d->stage = TB_FRAME_READBACK;
	ret = tb_read(d, TB_INPUT, sizeof(frame), d->readback);
	if (ret)
		return ret;
	if (memcmp(frame, d->readback, sizeof(frame))) {
		d->readback_conflicts++;
		memcpy(d->conflict_frame, d->readback, sizeof(d->readback));
		return -ESTALE;
	}

	d->stage = TB_POST_IDLE;
	ret = tb_idle(d, false);
	if (ret)
		return ret;

	memset(&m, 0, sizeof(m));
	b[0] = 9;
	put_unaligned_le32(TB_STATUS, b + 1);
	b[5] = 0x10;
	d->changed = true;
	d->stage = TB_DOORBELL;
	ret = tb_rpc(d, &m);
	memcpy(d->write_reply, b, sizeof(d->write_reply));
	d->sent++;
	if (ret)
		return ret;

	d->stage = TB_COMPLETION;
	return tb_idle(d, true);
}

static int tb_send(struct tb_data *d, unsigned int policy_deci_c)
{
	unsigned int i;
	int ret = 0;

	for (i = 0; i < TB_SEND_ATTEMPTS; i++) {
		ret = tb_send_once(d, policy_deci_c);
		if (!ret) {
			if (i)
				d->recovered_sends++;
			d->stage = TB_NONE;
			return 0;
		}
		if (ret != -EBUSY && ret != -EAGAIN && ret != -ESTALE)
			return ret;
		d->last_retry_error = ret;
		d->last_retry_stage = d->stage;
		if (i + 1 < TB_SEND_ATTEMPTS) {
			d->send_retries++;
			usleep_range(5000, 10000);
		}
	}
	return ret;
}

static int tb_restore(struct tb_data *d)
{
	int ret;

	if (!d->changed)
		return 0;
	ret = tb_send(d, 0);
	if (!ret) {
		d->changed = false;
		d->policy_deci_c = 0;
		d->deadline = 0;
	}
	d->restore_error = ret;
	return ret;
}

static void tb_tick(struct work_struct *work)
{
	struct tb_data *d = container_of(to_delayed_work(work), struct tb_data, tick);
	int ret;

	mutex_lock(&d->lock);
	if (d->active && time_after_eq(jiffies, d->deadline))
		d->active = false;
	if (d->active && auto_renew) {
		ret = tb_send(d, d->policy_deci_c);
		if (ret == -EBUSY || ret == -EAGAIN) {
			d->skipped++;
			d->consecutive_busy++;
			if (d->consecutive_busy >= 6) {
				d->last_error = ret;
				d->active = false;
			}
		} else if (ret) {
			d->last_error = ret;
			d->active = false;
		} else {
			d->consecutive_busy = 0;
			d->last_error = 0;
		}
	}
	if (!d->active && d->changed) {
		d->restore_tries++;
		ret = tb_restore(d);
		pr_info(TB_DRV_NAME ": thermal input restore=%d attempts=%u\n",
			ret, d->restore_tries);
	}
	if (!d->removing && (d->active || d->changed))
		mod_delayed_work(system_wq, &d->tick,
				 d->active ? TB_PERIOD : TB_RESTORE_PERIOD);
	mutex_unlock(&d->lock);
}

static ssize_t status_show(struct device *dev, struct device_attribute *a, char *out)
{
	struct tb_data *d = tb_state;
	u8 native[4] = { 0 }, duty[3] = { 0 };
	char owner[32] = "(none)";
	int ro, rt, rs, rn, rd;
	ssize_t len;

	mutex_lock(&d->lock);
	ro = tb_check_owner(d, owner, sizeof(owner));
	rt = tb_tach(d);
	rs = tb_idle(d, false);
	rn = tb_read(d, TB_NATIVE, 4, native);
	rd = tb_read(d, TB_DUTY, 3, duty);
	if (!rd && (duty[0] > 100 || duty[2] > 100))
		rd = -EBADMSG;
	len = sysfs_emit(out,
		"serial=%s owner=%s owner_error=%d read_only=%u auto_renew=%u lease_sec=%u active=%u changed=%u policy_c=%u policy_deci_c=%u rpm=%u,%u baseline_rpm=%u,%u tach_error=%d idle_error=%d native_error=%d native=%u,%u duty_error=%d duty_percent=%u,%u mailbox=%#x sent=%u skipped=%u last_error=%d restore_error=%d lease_ms=%u frame=%*phN write_reply=%*phN rpc_busy_retries=%u send_retries=%u recovered_sends=%u readback_conflicts=%u native_conflicts=%u consecutive_busy=%u last_retry_error=%d last_retry_stage=%u conflict_frame=%*phN conflict_native=%*phN\n",
		expected_serial, owner, ro, (unsigned int)read_only,
		(unsigned int)auto_renew, lease_sec,
		d->active, d->changed, d->policy_deci_c / 10U, d->policy_deci_c,
		d->rpm[0], d->rpm[1], d->base_rpm[0], d->base_rpm[1],
		rt, rs, rn, get_unaligned_le16(native), get_unaligned_le16(native + 2),
		rd, duty[0], duty[2], d->mailbox, d->sent, d->skipped,
		d->last_error, d->restore_error,
		d->deadline && time_before(jiffies, d->deadline) ?
			jiffies_to_msecs(d->deadline - jiffies) : 0,
		8, d->readback, 8, d->write_reply,
		d->rpc_busy_retries, d->send_retries, d->recovered_sends,
		d->readback_conflicts, d->native_conflicts, d->consecutive_busy,
		d->last_retry_error, d->last_retry_stage,
		8, d->conflict_frame, 4, d->conflict_native);
	mutex_unlock(&d->lock);
	return len;
}

static ssize_t tb_set_policy(struct device *dev, unsigned int value, size_t n)
{
	struct tb_data *d = tb_state;
	int ret;

	if (!capable(CAP_SYS_ADMIN))
		return -EPERM;
	if (read_only)
		return -EROFS;
	if (value && (value < 300U || value > 1700U))
		return -ERANGE;

	mutex_lock(&d->lock);
	if (d->removing) {
		ret = -ENODEV;
		goto out;
	}
	if (!value) {
		d->active = false;
		ret = tb_restore(d);
		if (!ret)
			cancel_delayed_work(&d->tick);
		goto out;
	}
	ret = tb_send(d, value);
	if (ret) {
		if ((ret == -EBUSY || ret == -EAGAIN) && d->active &&
		    time_before(jiffies, d->deadline)) {
			d->skipped++;
			mutex_unlock(&d->lock);
			return ret;
		}
		d->active = false;
		d->restore_error = tb_restore(d);
		if (d->changed)
			mod_delayed_work(system_wq, &d->tick, TB_PERIOD);
		goto out;
	}
	d->policy_deci_c = value;
	d->active = true;
	d->restore_tries = 0;
	d->consecutive_busy = 0;
	d->deadline = jiffies + d->lease_jiffies;
	mod_delayed_work(system_wq, &d->tick, TB_PERIOD);
out:
	d->last_error = ret;
	if (ret || !value)
		dev_info(dev, "policy_deci_c=%u result=%d active=%u restore=%d\n",
			 value, ret, d->active, d->restore_error);
	mutex_unlock(&d->lock);
	return ret ? ret : n;
}

static ssize_t boost_store(struct device *dev, struct device_attribute *a,
			   const char *in, size_t n)
{
	unsigned int value;
	int ret = kstrtouint(in, 10, &value);

	if (ret)
		return ret;
	if (value && value != TB_FULL_C)
		return -ERANGE;
	return tb_set_policy(dev, value * 10U, n);
}

static ssize_t policy_deci_c_store(struct device *dev, struct device_attribute *a,
				   const char *in, size_t n)
{
	unsigned int value;
	int ret = kstrtouint(in, 10, &value);

	if (ret)
		return ret;
	return tb_set_policy(dev, value, n);
}

static DEVICE_ATTR_RO(status);
static DEVICE_ATTR_WO(boost);
static DEVICE_ATTR_WO(policy_deci_c);

static struct attribute *tb_attrs[] = {
	&dev_attr_status.attr,
	&dev_attr_boost.attr,
	&dev_attr_policy_deci_c.attr,
	NULL,
};
ATTRIBUTE_GROUPS(tb);

static int tb_reboot(struct notifier_block *nb, unsigned long a, void *p)
{
	struct tb_data *d = container_of(nb, struct tb_data, reboot);

	mutex_lock(&d->lock);
	d->active = false;
	tb_restore(d);
	mutex_unlock(&d->lock);
	return NOTIFY_DONE;
}

static int __init tb_init(void)
{
	struct device *oem_dev = NULL, *pkt_dev = NULL;
	struct tb_data *d = NULL;
	struct ffa_send_direct_data2 m = { 0 };
	u8 *b = (u8 *)m.data, native[4];
	char owner[32] = "(none)";
	int ret, i;

	if (!tb_platform()) {
		pr_err(TB_DRV_NAME ": DMI platform/serial/BIOS/UUID mismatch\n");
		return -ENODEV;
	}
	if (lease_sec < TB_MIN_LEASE_SEC || lease_sec > TB_MAX_LEASE_SEC) {
		pr_err(TB_DRV_NAME ": lease_sec=%u out of range [%u..%u]\n",
		       lease_sec, TB_MIN_LEASE_SEC, TB_MAX_LEASE_SEC);
		return -EINVAL;
	}

	oem_dev = bus_find_device(&ffa_bus_type, NULL, &tb_oem, tb_match);
	if (!oem_dev) {
		pr_err(TB_DRV_NAME ": FF-A OEM service not found\n");
		return -ENODEV;
	}
	pkt_dev = bus_find_device(&ffa_bus_type, NULL, &tb_packet, tb_match);
	if (!pkt_dev) {
		pr_err(TB_DRV_NAME ": FF-A packet service not found\n");
		ret = -ENODEV;
		goto err_put_oem;
	}

	if (!tb_service(to_ffa_dev(oem_dev)) || !tb_service(to_ffa_dev(pkt_dev))) {
		pr_err(TB_DRV_NAME ": FF-A service version/properties mismatch\n");
		ret = -ENODEV;
		goto err_put_both;
	}

	d = kzalloc(sizeof(*d), GFP_KERNEL);
	if (!d) {
		ret = -ENOMEM;
		goto err_put_both;
	}
	d->oem = to_ffa_dev(oem_dev);
	d->packet = to_ffa_dev(pkt_dev);
	d->lease_jiffies = lease_sec * HZ;
	mutex_init(&d->lock);
	INIT_DELAYED_WORK(&d->tick, tb_tick);

	ret = tb_check_owner(d, owner, sizeof(owner));
	if (ret) {
		pr_err(TB_DRV_NAME ": arm-ffa OEM device owned by '%s', refusing\n", owner);
		goto err_free;
	}

	/* One read-only EC capability check on arm-ffa-18 (packet service). */
	b[0] = 2;
	ret = d->packet->ops->msg_ops->sync_send_receive2(d->packet, &m);
	if (ret || b[0] > 1) {
		pr_err(TB_DRV_NAME ": packet preflight failed ret=%d state=%u\n", ret, b[0]);
		ret = ret ? ret : -EBUSY;
		goto err_free;
	}
	memset(&m, 0, sizeof(m));
	b[0] = 1;
	b[1] = 1;
	b[3] = 10;
	ret = d->packet->ops->msg_ops->sync_send_receive2(d->packet, &m);
	if (ret || get_unaligned_le32(b)) {
		pr_err(TB_DRV_NAME ": capability request failed ret=%d err=%u\n",
		       ret, get_unaligned_le32(b));
		ret = ret ? ret : -EREMOTEIO;
		goto err_free;
	}
	for (i = 0; i < 30; i++) {
		memset(&m, 0, sizeof(m));
		b[0] = 2;
		ret = d->packet->ops->msg_ops->sync_send_receive2(d->packet, &m);
		if (ret || b[0] != 2)
			break;
		msleep(10);
	}
	if (ret || b[0]) {
		pr_err(TB_DRV_NAME ": capability poll failed ret=%d state=%u\n", ret, b[0]);
		ret = ret ? ret : -EIO;
		goto err_free;
	}
	if (memcmp(b + 1, (u8[]){1, 0, 0xcf, 3, 0xfe, 0x10, 0xcf, 3, 0xfe, 0x10}, 10)) {
		pr_err(TB_DRV_NAME ": unexpected EC capability %*phN (requires EC 3.13.7)\n",
		       10, b + 1);
		ret = -EOPNOTSUPP;
		goto err_free;
	}

	ret = tb_canary(d);
	if (ret) {
		pr_err(TB_DRV_NAME ": EC RTC canary failed (%d)\n", ret);
		goto err_free;
	}
	ret = tb_idle(d, false);
	if (ret) {
		pr_err(TB_DRV_NAME ": EC mailbox busy at load (%d, status=%#x)\n",
		       ret, d->mailbox);
		goto err_free;
	}
	ret = tb_read(d, TB_NATIVE, 4, native);
	if (ret) {
		pr_err(TB_DRV_NAME ": EC native read failed (%d)\n", ret);
		goto err_free;
	}
	if ((get_unaligned_le16(native) != 975 || get_unaligned_le16(native + 2) != 975) &&
	    (get_unaligned_le16(native) != 65535 || get_unaligned_le16(native + 2) != 65535)) {
		pr_err(TB_DRV_NAME ": unexpected EC native baseline %u,%u\n",
		       get_unaligned_le16(native), get_unaligned_le16(native + 2));
		if (!read_only) {
			ret = -ESTALE;
			goto err_free;
		}
	}
	memcpy(d->native_baseline, native, sizeof(native));

	ret = tb_tach(d);
	if (ret) {
		pr_warn(TB_DRV_NAME ": EC tach read failed or out of range (%d, rpm=%u,%u)\n",
			ret, d->rpm[0], d->rpm[1]);
		if (!read_only || ret != -EBADMSG || d->rpm[0] > 6000 || d->rpm[1] > 6000)
			goto err_free;
	}
	memcpy(d->base_rpm, d->rpm, sizeof(d->rpm));

	d->reboot.notifier_call = tb_reboot;
	ret = register_reboot_notifier(&d->reboot);
	if (ret)
		goto err_free;

	tb_state = d;
	d->faux = faux_device_create_with_groups(TB_DRV_NAME, NULL, NULL, tb_groups);
	if (!d->faux) {
		tb_state = NULL;
		unregister_reboot_notifier(&d->reboot);
		ret = -ENOMEM;
		goto err_free;
	}

	dev_info(&d->faux->dev,
		 "ready (non-binding, owner=%s, read_only=%u, lease_sec=%u, auto_renew=%u, rpm=%u,%u, native=%u,%u)\n",
		 owner, (unsigned int)read_only, lease_sec, (unsigned int)auto_renew,
		 d->rpm[0], d->rpm[1],
		 get_unaligned_le16(native), get_unaligned_le16(native + 2));
	return 0;

err_free:
	kfree(d);
err_put_both:
	put_device(pkt_dev);
err_put_oem:
	put_device(oem_dev);
	return ret;
}

static void __exit tb_exit(void)
{
	struct tb_data *d = tb_state;

	if (!d)
		return;
	faux_device_destroy(d->faux);
	unregister_reboot_notifier(&d->reboot);
	mutex_lock(&d->lock);
	d->removing = true;
	d->active = false;
	mutex_unlock(&d->lock);
	cancel_delayed_work_sync(&d->tick);
	d->faux = NULL;
	mutex_lock(&d->lock);
	d->restore_error = tb_restore(d);
	pr_info(TB_DRV_NAME ": unloaded restore=%d changed=%u\n",
		d->restore_error, d->changed);
	mutex_unlock(&d->lock);
	put_device(&d->packet->dev);
	put_device(&d->oem->dev);
	tb_state = NULL;
	kfree(d);
}

module_init(tb_init);
module_exit(tb_exit);

MODULE_LICENSE("GPL");
MODULE_AUTHOR("DGX Spark Fan Control Suite contributors / SparkBreeze");
MODULE_DESCRIPTION("DGX Spark EC 3.13.7 non-binding leased fan-policy controller");
MODULE_VERSION("0.5.1");
