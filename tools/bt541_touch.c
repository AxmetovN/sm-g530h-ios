/* Zinitix BT541 touchscreen for SM-G530H, polled from one kernel thread.
 * Pins (from the stock kernel): SDA gpio18, SCL gpio19 (bit-banged), INT gpio13, power enable gpio73.
 * Code only: this is placed in read-only kernel text, so there are no writable globals. */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long u64;

extern u64 ml_io_map(u64 pa, u64 size);
extern void IODelay(unsigned us);
extern void IOSleep(unsigned ms);
extern int kernel_thread_start(void (*fn)(void *, int), void *arg, void **thread);
extern void thread_deallocate(void *thread);
extern void sweet_hid_touch(int finger, int down, int x, int y);
extern void sweet_hid_key(int key, int down);      /* 1 volume up, 3 home */
extern void kp(const char *fmt, u64 a, u64 b);   /* printf with Darwin's stack varargs */

extern void *unserialize(const char *xml, void **err);              /* OSUnserializeXML */
extern int set_property(void *entry, const char *key, void *object);  /* IORegistryEntry::setProperty */
extern void *volatile g_touch, *volatile g_buttons;                  /* the two SweetHID services */

#define PLUGIN "<string>IOHIDFamily.kext/PlugIns/IOHIDLib.plugin</string>"
/* No room left in the first cave: this part goes over the unused DTrace fasttrap ioctl. */
static const char types_xml[] __attribute__((section(".extra.ro"))) =
	"<dict><key>7DDEECA8-A7B4-11DA-8A0E-0014519758EF</key>" PLUGIN
	"<key>0516B563-B15B-11DA-96EB-0014519758EF</key>" PLUGIN "</dict>";

#define SDA 18
#define SCL 19
#define INT 13
#define PWR 73
#define HOME 109             /* buttons are active low */
#define VOLUP 107
#define ADDR 0x20
#define FINGERS 5

struct bus { volatile u32 *cfg_sda, *cfg_scl, *io_sda, *io_scl; };

#define CFG_OD_LOW  0x2C3u   /* gpio, pull-up, 16 mA, output enabled */
#define CFG_OD_HIGH 0x0C3u   /* same, output disabled: the pull-up raises the line */

static void sda(struct bus *b, int high) { *b->cfg_sda = high ? CFG_OD_HIGH : CFG_OD_LOW; IODelay(3); }
static int scl(struct bus *b, int high)
{
	*b->cfg_scl = high ? CFG_OD_HIGH : CFG_OD_LOW;
	IODelay(3);
	if (high) {                               /* allow clock stretching */
		for (int i = 0; i < 2000; i++) {
			if (*b->io_scl & 1) return 0;
			IODelay(1);
		}
		return -1;
	}
	return 0;
}
static void start(struct bus *b) { sda(b, 1); scl(b, 1); sda(b, 0); scl(b, 0); }
static void stop(struct bus *b) { sda(b, 0); scl(b, 1); sda(b, 1); }
static int put(struct bus *b, u8 v)
{
	for (int i = 7; i >= 0; i--) { sda(b, (v >> i) & 1); scl(b, 1); scl(b, 0); }
	sda(b, 1);
	int err = scl(b, 1);
	int nak = *b->io_sda & 1;
	scl(b, 0);
	return err || nak;
}
static u8 get(struct bus *b, int last)
{
	u8 v = 0;
	sda(b, 1);
	for (int i = 0; i < 8; i++) { scl(b, 1); v = (u8)((v << 1) | (*b->io_sda & 1)); scl(b, 0); }
	sda(b, last); scl(b, 1); scl(b, 0);
	return v;
}
static int send(struct bus *b, const u8 *p, int n)
{
	int err = 0;
	start(b);
	err |= put(b, ADDR << 1);
	for (int i = 0; i < n && !err; i++) err |= put(b, p[i]);
	stop(b);
	return err;
}
static int cmd(struct bus *b, u16 reg)
{
	u8 m[2] = { (u8)reg, (u8)(reg >> 8) };
	int err = send(b, m, 2);
	IODelay(50);
	return err;
}
static int wr(struct bus *b, u16 reg, u16 val)
{
	u8 m[4] = { (u8)reg, (u8)(reg >> 8), (u8)val, (u8)(val >> 8) };
	int err = send(b, m, 4);
	IODelay(50);
	return err;
}
static int rd(struct bus *b, u16 reg, u8 *out, int n)
{
	if (cmd(b, reg)) return -1;
	start(b);
	if (put(b, (ADDR << 1) | 1)) { stop(b); return -1; }
	for (int i = 0; i < n; i++) out[i] = get(b, i == n - 1);
	stop(b);
	IODelay(50);
	return 0;
}

static int chip_init(struct bus *b)
{
	u8 id[2] = { 0, 0 };
	int err = wr(b, 0xC000, 1);              /* vendor commands on */
	IODelay(10);
	rd(b, 0xCC00, id, 2);
	err |= cmd(b, 0xC004);                   /* clear interrupt */
	IODelay(10);
	err |= wr(b, 0xC002, 1);                 /* NVM init */
	IOSleep(2);
	err |= wr(b, 0xC001, 1);                 /* start firmware */
	IOSleep(150);
	err |= cmd(b, 0x0000);                   /* software reset */
	IOSleep(20);
	err |= wr(b, 0x00F0, 0);                 /* interrupt mask off while configuring */
	err |= wr(b, 0x0010, 2);                 /* point report mode */
	err |= wr(b, 0x0015, FINGERS);
	err |= wr(b, 0x00C0, 540);
	err |= wr(b, 0x00C1, 960);
	err |= wr(b, 0x00F0, 0xF00E);            /* point count, down, move, up */
	for (int i = 0; i < 10; i++) { cmd(b, 0x0003); IODelay(10); }
	kp("BT541: chip code 0x%x, init err %d\n", (u64)(id[0] | (id[1] << 8)), (u64)err);
	return err;
}

/* The panel takes blue first: swap red and blue in the scanout pipe that lk2nd set up
 * (MDP5 on MSM8916: RGB0 at 0x01a15000, CTL0 at 0x01a02000, flush bit 3). */
static void fix_colors(void)
{
	volatile u32 *pipe = (volatile u32 *)ml_io_map(0x01a15000UL, 0x1000);
	volatile u32 *ctl = (volatile u32 *)ml_io_map(0x01a02000UL, 0x1000);
	if (!pipe || !ctl) return;
	u32 old = pipe[0x34 / 4], now = 0, seen = 0;   /* four bytes: 0=G 1=B 2=R 3=A */
	for (int i = 0; i < 4; i++) {
		u32 c = (old >> (8 * i)) & 0xff;
		if (c == 1) { c = 2; seen |= 1; } else if (c == 2) { c = 1; seen |= 2; }
		now |= c << (8 * i);
	}
	if (seen == 3) {
		pipe[0x34 / 4] = now;
		ctl[0x18 / 4] = 1u << 3;
	}
}

/* backboardd opens an HID service only through the plug-in named in IOCFPlugInTypes. */
static __attribute__((noinline, section(".extra.text"))) void publish_plugins(void)
{
	for (int i = 0; i < 100 && !(g_touch && g_buttons); i++) IOSleep(100);
	void *types = unserialize(types_xml, 0);
	void *a = g_touch, *b = g_buttons;
	if (types && a) set_property(a, "IOCFPlugInTypes", types);
	if (types && b) set_property(b, "IOCFPlugInTypes", types);
	kp("HIDPLUG: types %d services %d\n", types != 0, (a != 0) + (b != 0));
}

static void touch_thread(void *arg, int result)
{
	(void)arg; (void)result;
	publish_plugins();
	IOSleep(20000);                          /* let the display and HID services come up */
	fix_colors();
	volatile u32 *psda = (volatile u32 *)ml_io_map(0x01000000UL + SDA * 0x1000UL, 0x1000);
	volatile u32 *pscl = (volatile u32 *)ml_io_map(0x01000000UL + SCL * 0x1000UL, 0x1000);
	volatile u32 *pint = (volatile u32 *)ml_io_map(0x01000000UL + INT * 0x1000UL, 0x1000);
	volatile u32 *ppwr = (volatile u32 *)ml_io_map(0x01000000UL + PWR * 0x1000UL, 0x1000);
	volatile u32 *phome = (volatile u32 *)ml_io_map(0x01000000UL + HOME * 0x1000UL, 0x1000);
	volatile u32 *pvol = (volatile u32 *)ml_io_map(0x01000000UL + VOLUP * 0x1000UL, 0x1000);
	if (!psda || !pscl || !pint || !ppwr || !phome || !pvol) return;
	phome[0] = 0x003; pvol[0] = 0x003;       /* inputs, pull-up */
	struct bus b = { psda, pscl, psda + 1, pscl + 1 };
	psda[1] = 0; pscl[1] = 0;                /* output latch low: open drain */
	sda(&b, 1); scl(&b, 1);
	pint[0] = 0x003;                         /* input, pull-up */
	ppwr[1] = 0; ppwr[0] = 0x200; IOSleep(100);
	ppwr[1] = 2; IOSleep(100);               /* power on */
	int tries = 0, touch = 1;
	while (chip_init(&b)) {
		if (++tries == 5) { kp("BT541: giving up, sda %d scl %d\n", *b.io_sda & 1, *b.io_scl & 1); touch = 0; break; }
		IOSleep(1000);
	}
	int home = 0, vol = 0;
	u32 active = 0;
	int lx[FINGERS], ly[FINGERS];
	for (int i = 0; i < FINGERS; i++) { lx[i] = 0; ly[i] = 0; }
	for (;;) {
		IOSleep(8);
		int h = !(phome[1] & 1), v = !(pvol[1] & 1);
		if (h != home) { home = h; sweet_hid_key(3, h); }
		if (v != vol) { vol = v; sweet_hid_key(1, v); }
		if (!touch || (pint[1] & 1)) continue;   /* no touch to report */
		u8 ev[4 + FINGERS * 6];
		if (rd(&b, 0x0080, ev, sizeof(ev))) { IOSleep(100); continue; }
		for (int i = 0; i < FINGERS; i++) {
			const u8 *p = ev + 4 + i * 6;
			int x = p[0] | (p[1] << 8), y = p[2] | (p[3] << 8);
			u8 s = p[5];
			int down = (s & 1) && !(s & 8) && x < 540 && y < 960;
			if (down) {
				lx[i] = x; ly[i] = y;
				active |= 1u << i;
				sweet_hid_touch(i, 1, x * 2, y * 5 / 2);   /* the HID driver expects 1080x2400 */
			} else if (active & (1u << i)) {
				active &= ~(1u << i);
				sweet_hid_touch(i, 0, lx[i] * 2, ly[i] * 5 / 2);
			}
		}
		cmd(&b, 0x0003);
	}
}

__attribute__((section(".text.entry"), used)) void bt541_start(void)
{
	void *thread = 0;
	if (kernel_thread_start(touch_thread, 0, &thread) == 0) thread_deallocate(thread);
}
