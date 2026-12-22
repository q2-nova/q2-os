/* Freestanding MIPS O32 PID 1 bootstrap for Shanling Q2.
 *
 * Normal boot: mounts base filesystems, mounts the SquashFS root from the
 * skip-bad MTD rootfs device, switches root, frees initramfs memory, and
 * execs /sbin/q2-installed-init without loading libc or busybox.
 *
 * Corrupt/missing root recovery: decompresses /rescue.cpio.xz in-place into
 * initramfs using XZ Embedded (0BSD) and execs /sbin/rescue-init.
 */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "xz/xz_config.h"

/* MIPS O32 Linux syscall numbers (__NR_Linux = 4000). */
#define NR_EXIT        4001
#define NR_FORK        4002
#define NR_READ        4003
#define NR_WRITE       4004
#define NR_CLOSE       4006
#define NR_EXECVE      4011
#define NR_CHDIR       4012
#define NR_MOUNT       4021
#define NR_IOCTL       4054
#define NR_UMASK       4060
#define NR_CHROOT      4061
#define NR_DUP2        4063
#define NR_SETHOSTNAME 4074
#define NR_MUNMAP      4091
#define NR_SETPRIORITY 4097
#define NR_LLSEEK      4140
#define NR_NANOSLEEP   4166
#define NR_MMAP2       4210
#define NR_GETDENTS64  4219
#define NR_EXIT_GROUP  4246
#define NR_OPENAT      4288
#define NR_MKDIRAT     4289
#define NR_UNLINKAT    4294
#define NR_SYMLINKAT   4297
#define NR_FCHMODAT    4299
#define NR_FACCESSAT   4300
#define NR_STATX       4366

/* MIPS Linux ABI constants. */
#define AT_FDCWD            (-100)
#define AT_SYMLINK_NOFOLLOW 0x100
#define AT_REMOVEDIR        0x200

#define O_RDONLY    0x00000
#define O_WRONLY    0x00001
#define O_RDWR      0x00002
#define O_APPEND    0x00008
#define O_CREAT     0x00100
#define O_TRUNC     0x00200
#define O_DIRECTORY 0x10000
#define O_NOFOLLOW  0x20000
#define O_CLOEXEC   0x80000

#define X_OK 1

#define S_IFMT   0170000
#define S_IFDIR  0040000
#define S_IFBLK  0060000
#define S_IFREG  0100000
#define S_IFLNK  0120000

#define MS_RDONLY 1UL
#define MS_NOSUID 2UL
#define MS_NODEV  4UL
#define MS_BIND   4096UL
#define MS_MOVE   8192UL

#define PROT_READ     1
#define PROT_WRITE    2
#define MAP_PRIVATE   0x0002
#define MAP_ANONYMOUS 0x0800

#define STATX_TYPE 0x0001U
#define STATX_SIZE 0x0200U

#define EBADMSG 77
#define MTD_NANDFLASH 4
#define UBI_DEV_NUM_AUTO (-1)
/* Exact MIPS O32 ioctl encodings (verified against SDK UAPI headers). */
#define MEMGETINFO     0x40204d01UL
#define MEMGETBADBLOCK 0x80084d0bUL
#define UBI_IOCATT     0x80186f40UL

struct mtd_info_user {
	uint8_t  type;
	uint8_t  __pad0[3];
	uint32_t flags;
	uint32_t size;
	uint32_t erasesize;
	uint32_t writesize;
	uint32_t oobsize;
	uint64_t padding;
};

struct ubi_attach_req {
	int32_t ubi_num;
	int32_t mtd_num;
	int32_t vid_hdr_offset;
	int16_t max_beb_per1024;
	int8_t  padding[10];
};

_Static_assert(sizeof(struct mtd_info_user) == 32, "mtd_info_user ABI size");
_Static_assert(sizeof(struct ubi_attach_req) == 24, "ubi_attach_req ABI size");

struct statx_buf {
	uint32_t stx_mask;
	uint32_t stx_blksize;
	uint64_t stx_attributes;
	uint32_t stx_nlink;
	uint32_t stx_uid;
	uint32_t stx_gid;
	uint16_t stx_mode;
	uint16_t __spare0;
	uint64_t stx_ino;
	uint64_t stx_size;
	uint64_t stx_blocks;
	uint64_t stx_attributes_mask;
	uint64_t stx_times[8];
	uint32_t stx_rdev_major;
	uint32_t stx_rdev_minor;
	uint32_t stx_dev_major;
	uint32_t stx_dev_minor;
	uint64_t __spare2[14];
};

struct dirent64 {
	uint64_t d_ino;
	int64_t  d_off;
	uint16_t d_reclen;
	uint8_t  d_type;
	char     d_name[];
};

struct timespec32 {
	long tv_sec;
	long tv_nsec;
};

/* --- MIPS O32 raw syscalls --- */
static inline long sys0(long nr)
{
	register long v0 __asm__("$2") = nr;
	register long r7 __asm__("$7");
	__asm__ __volatile__("syscall"
			     : "+r"(v0), "=r"(r7)
			     :
			     : "$1", "$3", "$8", "$9", "$10", "$11", "$12",
			       "$13", "$14", "$15", "$24", "$25", "hi", "lo", "memory");
	return r7 ? -v0 : v0;
}

static inline long sys1(long nr, long a0)
{
	register long v0 __asm__("$2") = nr;
	register long r4 __asm__("$4") = a0;
	register long r7 __asm__("$7");
	__asm__ __volatile__("syscall"
			     : "+r"(v0), "=r"(r7)
			     : "r"(r4)
			     : "$1", "$3", "$8", "$9", "$10", "$11", "$12",
			       "$13", "$14", "$15", "$24", "$25", "hi", "lo", "memory");
	return r7 ? -v0 : v0;
}

static inline long sys2(long nr, long a0, long a1)
{
	register long v0 __asm__("$2") = nr;
	register long r4 __asm__("$4") = a0;
	register long r5 __asm__("$5") = a1;
	register long r7 __asm__("$7");
	__asm__ __volatile__("syscall"
			     : "+r"(v0), "=r"(r7)
			     : "r"(r4), "r"(r5)
			     : "$1", "$3", "$8", "$9", "$10", "$11", "$12",
			       "$13", "$14", "$15", "$24", "$25", "hi", "lo", "memory");
	return r7 ? -v0 : v0;
}

static inline long sys3(long nr, long a0, long a1, long a2)
{
	register long v0 __asm__("$2") = nr;
	register long r4 __asm__("$4") = a0;
	register long r5 __asm__("$5") = a1;
	register long r6 __asm__("$6") = a2;
	register long r7 __asm__("$7");
	__asm__ __volatile__("syscall"
			     : "+r"(v0), "=r"(r7)
			     : "r"(r4), "r"(r5), "r"(r6)
			     : "$1", "$3", "$8", "$9", "$10", "$11", "$12",
			       "$13", "$14", "$15", "$24", "$25", "hi", "lo", "memory");
	return r7 ? -v0 : v0;
}

static inline long sys4(long nr, long a0, long a1, long a2, long a3)
{
	register long v0 __asm__("$2") = nr;
	register long r4 __asm__("$4") = a0;
	register long r5 __asm__("$5") = a1;
	register long r6 __asm__("$6") = a2;
	register long r7 __asm__("$7") = a3;
	__asm__ __volatile__("syscall"
			     : "+r"(v0), "+r"(r7)
			     : "r"(r4), "r"(r5), "r"(r6)
			     : "$1", "$3", "$8", "$9", "$10", "$11", "$12",
			       "$13", "$14", "$15", "$24", "$25", "hi", "lo", "memory");
	return r7 ? -v0 : v0;
}

static long __attribute__((noinline))
sys6(long nr, long a0, long a1, long a2, long a3, long a4, long a5)
{
	register long v0 __asm__("$2") = nr;
	register long r4 __asm__("$4") = a0;
	register long r5 __asm__("$5") = a1;
	register long r6 __asm__("$6") = a2;
	register long r7 __asm__("$7") = a3;
	register long s4 __asm__("$16") = a4;
	register long s5 __asm__("$17") = a5;
	__asm__ __volatile__(
		"addiu $sp, $sp, -32\n\t"
		"sw %[arg4], 16($sp)\n\t"
		"sw %[arg5], 20($sp)\n\t"
		"syscall\n\t"
		"addiu $sp, $sp, 32\n\t"
		: "+r"(v0), "+r"(r7)
		: "r"(r4), "r"(r5), "r"(r6), [arg4] "r"(s4), [arg5] "r"(s5)
		: "$1", "$3", "$8", "$9", "$10", "$11", "$12",
		  "$13", "$14", "$15", "$24", "$25", "hi", "lo", "memory");
	return r7 ? -v0 : v0;
}

static inline long sys5(long nr, long a0, long a1, long a2, long a3, long a4)
{
	return sys6(nr, a0, a1, a2, a3, a4, 0);
}

static inline long s_read(int fd, void *buf, size_t n) { return sys3(NR_READ, fd, (long)buf, (long)n); }
static inline long s_write(int fd, const void *buf, size_t n) { return sys3(NR_WRITE, fd, (long)buf, (long)n); }
static inline long s_close(int fd) { return sys1(NR_CLOSE, fd); }
static inline long s_openat(int dfd, const char *p, int f, int m) { return sys4(NR_OPENAT, dfd, (long)p, f, m); }
static inline long s_mkdirat(int dfd, const char *p, int m) { return sys3(NR_MKDIRAT, dfd, (long)p, m); }
static inline long s_unlinkat(int dfd, const char *p, int f) { return sys3(NR_UNLINKAT, dfd, (long)p, f); }
static inline long s_symlinkat(const char *t, int dfd, const char *l) { return sys3(NR_SYMLINKAT, (long)t, dfd, (long)l); }
static inline long s_fchmodat(int dfd, const char *p, int m) { return sys3(NR_FCHMODAT, dfd, (long)p, m); }
static inline long s_faccessat(int dfd, const char *p, int m) { return sys3(NR_FACCESSAT, dfd, (long)p, m); }
static inline long s_mount(const char *src, const char *tgt, const char *fs, unsigned long fl, const void *d)
{
	return sys5(NR_MOUNT, (long)src, (long)tgt, (long)fs, (long)fl, (long)d);
}
static inline long s_chdir(const char *p) { return sys1(NR_CHDIR, (long)p); }
static inline long s_chroot(const char *p) { return sys1(NR_CHROOT, (long)p); }
static inline long s_dup2(int o, int n) { return sys2(NR_DUP2, o, n); }
static inline long s_umask(int m) { return sys1(NR_UMASK, m); }
static inline long s_sethostname(const char *s, size_t n) { return sys2(NR_SETHOSTNAME, (long)s, (long)n); }
static inline long s_getdents64(int fd, void *buf, size_t n) { return sys3(NR_GETDENTS64, fd, (long)buf, (long)n); }
static inline long s_statx(int dfd, const char *p, int fl, unsigned int mask, struct statx_buf *st)
{
	return sys5(NR_STATX, dfd, (long)p, fl, (long)mask, (long)st);
}
static inline long s_execve(const char *p, char *const argv[], char *const envp[])
{
	return sys3(NR_EXECVE, (long)p, (long)argv, (long)envp);
}

/* --- Minimal libc primitives for freestanding + XZ Embedded --- */
void *memcpy(void *dst, const void *src, size_t n)
{
	uint8_t *d = (uint8_t *)dst;
	const uint8_t *s = (const uint8_t *)src;
	while (n--)
		*d++ = *s++;
	return dst;
}

void *memmove(void *dst, const void *src, size_t n)
{
	uint8_t *d = (uint8_t *)dst;
	const uint8_t *s = (const uint8_t *)src;
	if (d < s) {
		while (n--)
			*d++ = *s++;
	} else if (d > s) {
		d += n;
		s += n;
		while (n--)
			*--d = *--s;
	}
	return dst;
}

void *memset(void *dst, int c, size_t n)
{
	uint8_t *d = (uint8_t *)dst;
	while (n--)
		*d++ = (uint8_t)c;
	return dst;
}

int memcmp(const void *a, const void *b, size_t n)
{
	const uint8_t *x = (const uint8_t *)a, *y = (const uint8_t *)b;
	while (n--) {
		if (*x != *y)
			return (int)*x - (int)*y;
		x++;
		y++;
	}
	return 0;
}

/* Provide 64-bit left shift directly so freestanding MIPS build needs no libgcc. */
uint64_t __ashldi3(uint64_t v, int shift)
{
	uint32_t lo = (uint32_t)v;
	uint32_t hi = (uint32_t)(v >> 32);
	if (shift == 0)
		return v;
	if (shift >= 32)
		return ((uint64_t)(lo << (shift - 32))) << 32;
	return ((uint64_t)((hi << shift) | (lo >> (32 - shift))) << 32) | (lo << shift);
}

static size_t s_strlen(const char *s)
{
	size_t n = 0;
	while (s[n])
		n++;
	return n;
}

static bool s_streq(const char *a, const char *b)
{
	while (*a && *a == *b) {
		a++;
		b++;
	}
	return *a == *b;
}

/* Simple mmap-backed allocator used ONLY on the corrupt-root recovery path. */
struct alloc_hdr {
	size_t mapped_len;
	size_t pad;
};

void *boot_alloc(size_t size)
{
	size_t total = (size + sizeof(struct alloc_hdr) + 4095) & ~(size_t)4095;
	long r = sys6(NR_MMAP2, 0, (long)total, PROT_READ | PROT_WRITE,
		      MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
	if (r < 0 && r > -4096)
		return NULL;
	struct alloc_hdr *h = (struct alloc_hdr *)(uintptr_t)r;
	h->mapped_len = total;
	return h + 1;
}

void boot_free(void *ptr)
{
	if (!ptr)
		return;
	struct alloc_hdr *h = ((struct alloc_hdr *)ptr) - 1;
	sys2(NR_MUNMAP, (long)(uintptr_t)h, (long)h->mapped_len);
}

/* --- Bootmark matching os/install/bootstrap contract --- */
static void bootmark(const char *stage)
{
	struct statx_buf st;
	const char *path = "/run/q2/boot-times";
	if (s_statx(AT_FDCWD, path, AT_SYMLINK_NOFOLLOW, STATX_TYPE | STATX_SIZE, &st) == 0) {
		if ((st.stx_mode & S_IFMT) != S_IFREG || st.stx_size >= 65408)
			return;
	}
	int ufd = (int)s_openat(AT_FDCWD, "/proc/uptime", O_RDONLY | O_CLOEXEC, 0);
	if (ufd < 0)
		return;
	char ubuf[64];
	long n = s_read(ufd, ubuf, sizeof(ubuf) - 1);
	s_close(ufd);
	if (n <= 0)
		return;
	ubuf[n] = '\0';
	size_t len = 0;
	bool saw_dot = false;
	size_t before = 0, after = 0;
	while (len < (size_t)n && ubuf[len] != ' ' && ubuf[len] != '\t' && ubuf[len] != '\n') {
		char c = ubuf[len++];
		if (c == '.') {
			if (saw_dot)
				return;
			saw_dot = true;
		} else if (c >= '0' && c <= '9') {
			if (saw_dot)
				after++;
			else
				before++;
		} else {
			return;
		}
	}
	if (!saw_dot || before == 0 || after == 0)
		return;
	char line[160];
	size_t slen = s_strlen(stage);
	if (len + 1 + slen + 1 > sizeof(line))
		return;
	memcpy(line, ubuf, len);
	line[len] = ' ';
	memcpy(line + len + 1, stage, slen);
	line[len + 1 + slen] = '\n';
	int fd = (int)s_openat(AT_FDCWD, path, O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW | O_CLOEXEC, 0600);
	if (fd >= 0) {
		s_write(fd, line, len + 2 + slen);
		s_close(fd);
	}
}

static bool write_all(int fd, const void *buf, size_t n)
{
	const uint8_t *p = (const uint8_t *)buf;
	while (n > 0) {
		long w = s_write(fd, p, n);
		if (w <= 0)
			return false;
		p += w;
		n -= (size_t)w;
	}
	return true;
}

/* Locate /dev/mtdskip<N> whose /sys/class/mtd/mtd<N>/name == "rootfs". */
static bool find_rootfs_dev(char *out, size_t out_sz)
{
	int dfd = (int)s_openat(AT_FDCWD, "/sys/class/mtd", O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0);
	if (dfd < 0)
		return false;
	char buf[2048];
	bool found = false;
	for (;;) {
		long nread = s_getdents64(dfd, buf, sizeof(buf));
		if (nread <= 0)
			break;
		for (long pos = 0; pos < nread; ) {
			struct dirent64 *d = (struct dirent64 *)(buf + pos);
			pos += d->d_reclen;
			const char *name = d->d_name;
			if (name[0] != 'm' || name[1] != 't' || name[2] != 'd')
				continue;
			const char *digits = name + 3;
			if (!digits[0])
				continue;
			bool all_dig = true;
			for (const char *p = digits; *p; p++) {
				if (*p < '0' || *p > '9') {
					all_dig = false;
					break;
				}
			}
			if (!all_dig)
				continue;
			char npath[64];
			size_t nlen = s_strlen(name);
			if (nlen + 22 > sizeof(npath))
				continue;
			memcpy(npath, "/sys/class/mtd/", 15);
			memcpy(npath + 15, name, nlen);
			memcpy(npath + 15 + nlen, "/name", 6);
			int nfd = (int)s_openat(AT_FDCWD, npath, O_RDONLY | O_CLOEXEC, 0);
			if (nfd < 0)
				continue;
			char val[32];
			long vn = s_read(nfd, val, sizeof(val) - 1);
			s_close(nfd);
			if (vn <= 0)
				continue;
			while (vn > 0 && (val[vn - 1] == '\n' || val[vn - 1] == '\r'))
				vn--;
			val[vn] = '\0';
			if (s_streq(val, "rootfs")) {
				size_t dlen = s_strlen(digits);
				if (12 + dlen + 1 <= out_sz) {
					memcpy(out, "/dev/mtdskip", 12);
					memcpy(out + 12, digits, dlen + 1);
					found = true;
				}
			}
		}
	}
	s_close(dfd);
	return found;
}

static bool valid_ec_header(const uint8_t *header)
{
	uint32_t crc = 0xffffffffU;
	if (memcmp(header, "UBI#", 4) != 0 || header[4] != 1)
		return false;
	for (unsigned int i = 0; i < 60; i++) {
		crc ^= header[i];
		for (int bit = 0; bit < 8; bit++)
			crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1U)));
	}
	uint32_t stored = ((uint32_t)header[60] << 24) |
			  ((uint32_t)header[61] << 16) |
			  ((uint32_t)header[62] << 8) |
			  (uint32_t)header[63];
	return crc == stored;
}

static bool parse_u64_dec(const char *s, uint64_t *out)
{
	if (!s[0])
		return false;
	uint64_t v = 0;
	for (; *s; s++) {
		if (*s < '0' || *s > '9')
			return false;
		v = v * 10U + (uint64_t)(*s - '0');
	}
	*out = v;
	return true;
}

/* Pre-attach Q2's existing userdata UBI in a forked child while switch_root,
 * installed-init, and splash run. Replicates every safety check of ubi-attach.c
 * (single userdata partition, exact offset & NAND geometry, valid UBI# v1 EC
 * header CRC32). No erase, format, or volume creation. Operates solely on
 * pre-opened fds in the child so parent mount --move / chroot never races it.
 */
static void preattach_userdata_ubi(void)
{
	int dfd = (int)s_openat(AT_FDCWD, "/sys/class/mtd", O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0);
	if (dfd < 0)
		return;
	char buf[2048];
	unsigned int found = 0, selected = 0;
	char sel_digits[16];
	for (;;) {
		long nread = s_getdents64(dfd, buf, sizeof(buf));
		if (nread <= 0)
			break;
		for (long pos = 0; pos < nread; ) {
			struct dirent64 *d = (struct dirent64 *)(buf + pos);
			pos += d->d_reclen;
			const char *name = d->d_name;
			if (name[0] != 'm' || name[1] != 't' || name[2] != 'd')
				continue;
			const char *digits = name + 3;
			uint64_t idx = 0;
			if (!parse_u64_dec(digits, &idx) || idx > 64)
				continue;
			char npath[64];
			size_t nlen = s_strlen(name);
			if (nlen + 22 > sizeof(npath))
				continue;
			memcpy(npath, "/sys/class/mtd/", 15);
			memcpy(npath + 15, name, nlen);
			memcpy(npath + 15 + nlen, "/name", 6);
			int nfd = (int)s_openat(AT_FDCWD, npath, O_RDONLY | O_CLOEXEC, 0);
			if (nfd < 0)
				continue;
			char val[32];
			long vn = s_read(nfd, val, sizeof(val) - 1);
			s_close(nfd);
			if (vn <= 0)
				continue;
			while (vn > 0 && (val[vn - 1] == '\n' || val[vn - 1] == '\r'))
				vn--;
			val[vn] = '\0';
			if (s_streq(val, "userdata")) {
				selected = (unsigned int)idx;
				size_t dlen = s_strlen(digits);
				if (dlen < sizeof(sel_digits))
					memcpy(sel_digits, digits, dlen + 1);
				found++;
			}
		}
	}
	s_close(dfd);
	if (found != 1)
		return;

	char path[64];
	size_t dlen = s_strlen(sel_digits);
	memcpy(path, "/sys/class/mtd/mtd", 18);
	memcpy(path + 18, sel_digits, dlen);
	memcpy(path + 18 + dlen, "/offset", 8);
	int ofd = (int)s_openat(AT_FDCWD, path, O_RDONLY | O_CLOEXEC, 0);
	if (ofd < 0)
		return;
	char obuf[32];
	long on = s_read(ofd, obuf, sizeof(obuf) - 1);
	s_close(ofd);
	if (on <= 0)
		return;
	while (on > 0 && (obuf[on - 1] == '\n' || obuf[on - 1] == '\r'))
		on--;
	obuf[on] = '\0';
	uint64_t offset = 0;
	if (!parse_u64_dec(obuf, &offset) || offset != 0x6440000ULL)
		return;

	memcpy(path, "/dev/mtd", 8);
	memcpy(path + 8, sel_digits, dlen + 1);
	int mtd_fd = (int)s_openat(AT_FDCWD, path, O_RDONLY | O_CLOEXEC, 0);
	if (mtd_fd < 0)
		return;
	struct mtd_info_user info;
	memset(&info, 0, sizeof(info));
	if (sys3(NR_IOCTL, mtd_fd, (long)MEMGETINFO, (long)&info) != 0 ||
	    info.type != MTD_NANDFLASH || info.size != 0x18c0000U ||
	    info.erasesize != 0x20000U || info.writesize != 2048U) {
		s_close(mtd_fd);
		return;
	}
	int ctrl_fd = (int)s_openat(AT_FDCWD, "/dev/ubi_ctrl", O_RDWR | O_CLOEXEC, 0);
	if (ctrl_fd < 0) {
		s_close(mtd_fd);
		return;
	}
	int run_q2_dfd = (int)s_openat(AT_FDCWD, "/run/q2", O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0);
	if (run_q2_dfd < 0) {
		s_close(ctrl_fd);
		s_close(mtd_fd);
		return;
	}
	int mark_fd = (int)s_openat(run_q2_dfd, "ubi-preattaching",
				    O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0600);
	if (mark_fd < 0) {
		s_close(run_q2_dfd);
		s_close(ctrl_fd);
		s_close(mtd_fd);
		return;
	}
	s_close(mark_fd);

	long pid = sys0(NR_FORK);
	if (pid < 0) {
		s_unlinkat(run_q2_dfd, "ubi-preattaching", 0);
		s_close(run_q2_dfd);
		s_close(ctrl_fd);
		s_close(mtd_fd);
		return;
	}
	if (pid > 0) {
		s_close(run_q2_dfd);
		s_close(ctrl_fd);
		s_close(mtd_fd);
		return;
	}

	/* Child: validate UBI# EC header on first good PEB, then UBI_IOCATT. */
	bool valid = false;
	uint8_t header[64];
	for (uint64_t pos = 0; pos < (uint64_t)info.size; pos += (uint64_t)info.erasesize) {
		int64_t bad_pos = (int64_t)pos;
		long bad = sys3(NR_IOCTL, mtd_fd, (long)MEMGETBADBLOCK, (long)&bad_pos);
		if (bad < 0)
			break;
		if (bad > 0)
			continue;
		int64_t seek_res = 0;
		if (sys5(NR_LLSEEK, mtd_fd, (long)(pos >> 32), (long)(pos & 0xffffffffU),
			 (long)&seek_res, 0) < 0)
			break;
		long n = s_read(mtd_fd, header, sizeof(header));
		if (n == -EBADMSG)
			continue;
		if (n != (long)sizeof(header))
			break;
		if (valid_ec_header(header)) {
			valid = true;
			break;
		}
	}
	s_close(mtd_fd);
	if (valid) {
		struct ubi_attach_req req;
		memset(&req, 0, sizeof(req));
		req.ubi_num = UBI_DEV_NUM_AUTO;
		req.mtd_num = (int32_t)selected;
		if (sys3(NR_IOCTL, ctrl_fd, (long)UBI_IOCATT, (long)&req) == 0 && req.ubi_num >= 0) {
			/* Also mount UBIFS + bind /state immediately so UBIFS recovery
			 * runs in parallel with busybox/root-init instead of waiting for q2-state. */
			char prefix[32];
			prefix[0] = 'u'; prefix[1] = 'b'; prefix[2] = 'i';
			size_t plen = 3;
			int un = req.ubi_num;
			char digits[12];
			size_t dlen = 0;
			do { digits[dlen++] = (char)('0' + (un % 10)); un /= 10; } while (un > 0 && dlen < sizeof(digits));
			while (dlen > 0) prefix[plen++] = digits[--dlen];
			prefix[plen++] = '_';
			prefix[plen] = '\0';

			char vol_name[32];
			vol_name[0] = '\0';
			int matches = 0;
			int ufd = (int)s_openat(AT_FDCWD, "/sys/class/ubi",
						O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0);
			if (ufd >= 0) {
				char dbuf[2048];
				for (;;) {
					long nr = s_getdents64(ufd, dbuf, sizeof(dbuf));
					if (nr <= 0)
						break;
					for (long pos = 0; pos < nr; ) {
						struct dirent64 *de = (struct dirent64 *)(dbuf + pos);
						pos += de->d_reclen;
						if (memcmp(de->d_name, prefix, plen) != 0)
							continue;
						char np[64];
						size_t nl = s_strlen(de->d_name);
						if (nl + 6 >= sizeof(np))
							continue;
						memcpy(np, de->d_name, nl);
						memcpy(np + nl, "/name", 6);
						int nfd = (int)s_openat(ufd, np, O_RDONLY | O_CLOEXEC, 0);
						if (nfd < 0)
							continue;
						char vbuf[32];
						long vn = s_read(nfd, vbuf, sizeof(vbuf) - 1);
						s_close(nfd);
						if (vn > 0) {
							while (vn > 0 && (vbuf[vn - 1] == '\n' || vbuf[vn - 1] == '\r'))
								vn--;
							vbuf[vn] = '\0';
							if (s_streq(vbuf, "user_data")) {
								matches++;
								if (nl < sizeof(vol_name))
									memcpy(vol_name, de->d_name, nl + 1);
							}
						}
					}
				}
				s_close(ufd);
			}
			if (matches == 1 && vol_name[0]) {
				char devp[48];
				memcpy(devp, "/dev/", 5);
				memcpy(devp + 5, vol_name, s_strlen(vol_name) + 1);
				if (s_mount(devp, "/mnt/userdata", "ubifs", MS_NOSUID | MS_NODEV, NULL) == 0) {
					struct statx_buf st;
					bool dir_ok = false;
					if (s_statx(AT_FDCWD, "/mnt/userdata/q2-mainline", AT_SYMLINK_NOFOLLOW, STATX_TYPE, &st) == 0)
						dir_ok = ((st.stx_mode & S_IFMT) == S_IFDIR);
					else if (s_mkdirat(AT_FDCWD, "/mnt/userdata/q2-mainline", 0700) == 0)
						dir_ok = true;
					if (dir_ok && s_mount("/mnt/userdata/q2-mainline", "/state", NULL, MS_BIND, NULL) == 0) {
						static const char *const subdirs[2] = { "/state/Q2Navidrome", "/state/trust" };
						bool subs_ok = true;
						for (int k = 0; k < 2; k++) {
							if (s_statx(AT_FDCWD, subdirs[k], AT_SYMLINK_NOFOLLOW, STATX_TYPE, &st) == 0) {
								if ((st.stx_mode & S_IFMT) != S_IFDIR) { subs_ok = false; break; }
							} else if (s_mkdirat(AT_FDCWD, subdirs[k], 0700) != 0) {
								subs_ok = false; break;
							}
						}
						if (subs_ok) {
							int sfd = (int)s_openat(run_q2_dfd, "state-status",
										O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
							if (sfd >= 0) {
								s_write(sfd, "ready\n", 6);
								s_close(sfd);
							}
						}
					}
				}
			}
		}
	}
	s_close(ctrl_fd);
	s_unlinkat(run_q2_dfd, "ubi-preattaching", 0);
	s_close(run_q2_dfd);
	sys1(NR_EXIT_GROUP, 0);
}

static bool parse_u64_field(const char **pp, uint64_t *out)
{
	const char *p = *pp;
	while (*p == ' ')
		p++;
	if (*p < '0' || *p > '9')
		return false;
	uint64_t v = 0;
	while (*p >= '0' && *p <= '9') {
		v = v * 10 + (uint64_t)(*p - '0');
		p++;
	}
	*pp = p;
	*out = v;
	return true;
}

static void drain_fd_range(int fd, uint8_t *buf, size_t bsz, uint64_t off, uint64_t remaining)
{
	int64_t res = 0;
	if (sys5(NR_LLSEEK, fd, (long)(off >> 32), (long)(off & 0xffffffffU),
		 (long)&res, 0) < 0)
		return;
	while (remaining > 0) {
		size_t want = remaining > bsz ? bsz : (size_t)remaining;
		long n = s_read(fd, buf, want);
		if (n <= 0)
			break;
		remaining -= (uint64_t)n;
	}
}

/* Fork a freestanding page-cache warmer immediately after switching root so
 * q2nd + libs + fonts stream into RAM after busybox/ubi0 fastmap take their
 * initial uncontended burst on SPI-NAND. */
static void prewarm_root_files(void)
{
	if (s_faccessat(AT_FDCWD, "/etc/q2/bootstrap-readahead", 0) != 0)
		return;
	int run_q2_dfd = (int)s_openat(AT_FDCWD, "/run/q2",
				       O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0);
	if (run_q2_dfd < 0)
		return;
	int marker = (int)s_openat(run_q2_dfd, "bootstrap-ra-active",
				   O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
	if (marker >= 0)
		s_close(marker);
	long pid = sys0(NR_FORK);
	if (pid < 0) {
		s_unlinkat(run_q2_dfd, "bootstrap-ra-active", 0);
		s_close(run_q2_dfd);
		return;
	}
	if (pid > 0) {
		s_close(run_q2_dfd);
		return;
	}

	/* Brief yield so busybox + libc read uncontended first, then warm tiny
	 * init helpers; wait for ubi0+UBIFS mount at 'W' before streaming q2nd. */
	struct timespec32 ts = { .tv_sec = 0, .tv_nsec = 40000000L };
	sys2(NR_NANOSLEEP, (long)&ts, 0);

	int mfd = (int)s_openat(AT_FDCWD, "/etc/q2/bootstrap-readahead",
				O_RDONLY | O_CLOEXEC, 0);
	if (mfd >= 0) {
		char *manifest = boot_alloc(16384);
		uint8_t *buf = boot_alloc(131072);
		if (manifest && buf) {
			size_t total = 0;
			while (total < 16383) {
				long n = s_read(mfd, manifest + total, 16383 - total);
				if (n <= 0)
					break;
				total += (size_t)n;
			}
			manifest[total] = '\0';
			int open_fd = -1;
			char open_path[256];
			open_path[0] = '\0';
			char *p = manifest;
			while (*p) {
				char *eol = p;
				while (*eol && *eol != '\n')
					eol++;
				if (*eol == '\n')
					*eol++ = '\0';
				if (p[0] == 'W' && p[1] == '\0') {
					struct timespec32 wt = { .tv_sec = 0, .tv_nsec = 5000000L };
					for (int i = 0; i < 500; i++) {
						if (s_faccessat(run_q2_dfd, "ubi-preattaching", 0) != 0)
							break;
						sys2(NR_NANOSLEEP, (long)&wt, 0);
					}
				} else if (p[0] == 'T' && p[1] == ' ' && p[2] != '\0' && p[2] != '/') {
					int m = (int)s_openat(run_q2_dfd, p + 2,
							      O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
					if (m >= 0)
						s_close(m);
				} else if (p[0] == 'F' && p[1] == ' ' && p[2] == '/') {
					const char *path = p + 2;
					int fd = (int)s_openat(AT_FDCWD, path, O_RDONLY | O_CLOEXEC, 0);
					if (fd >= 0) {
						struct statx_buf st;
						if (s_statx(AT_FDCWD, path, 0, STATX_SIZE, &st) == 0 && st.stx_size > 0)
							drain_fd_range(fd, buf, 131072, 0, st.stx_size);
						s_close(fd);
					}
				} else if (p[0] == 'R' && p[1] == ' ') {
					const char *q = p + 2;
					uint64_t skip = 0, count = 0;
					if (parse_u64_field(&q, &skip) && parse_u64_field(&q, &count) && count > 0) {
						while (*q == ' ')
							q++;
						if (*q == '/') {
							if (!s_streq(open_path, q)) {
								if (open_fd >= 0)
									s_close(open_fd);
								open_fd = (int)s_openat(AT_FDCWD, q, O_RDONLY | O_CLOEXEC, 0);
								size_t plen = s_strlen(q);
								if (plen < sizeof(open_path))
									memcpy(open_path, q, plen + 1);
								else
									open_path[0] = '\0';
							}
							if (open_fd >= 0)
								drain_fd_range(open_fd, buf, 131072, skip * 131072ULL, count * 131072ULL);
						}
					}
				}
				p = eol;
			}
			if (open_fd >= 0)
				s_close(open_fd);
		}
		boot_free(buf);
		boot_free(manifest);
		s_close(mfd);
	}
	int done = (int)s_openat(run_q2_dfd, "bootstrap-ra-done",
				 O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
	if (done >= 0)
		s_close(done);
	s_unlinkat(run_q2_dfd, "bootstrap-ra-active", 0);
	s_close(run_q2_dfd);
	sys1(NR_EXIT_GROUP, 0);
}

/* Recursively unlink initramfs entries on the same st_dev as /, freeing RAM. */
static void free_initramfs_dir(int dirfd, uint32_t dev_maj, uint32_t dev_min)
{
	char buf[2048];
	for (;;) {
		long nread = s_getdents64(dirfd, buf, sizeof(buf));
		if (nread <= 0)
			break;
		for (long pos = 0; pos < nread; ) {
			struct dirent64 *d = (struct dirent64 *)(buf + pos);
			pos += d->d_reclen;
			if (s_streq(d->d_name, ".") || s_streq(d->d_name, ".."))
				continue;
			struct statx_buf st;
			if (s_statx(dirfd, d->d_name, AT_SYMLINK_NOFOLLOW, STATX_TYPE, &st) != 0)
				continue;
			if (st.stx_dev_major != dev_maj || st.stx_dev_minor != dev_min)
				continue;
			if ((st.stx_mode & S_IFMT) == S_IFDIR) {
				int sub = (int)s_openat(dirfd, d->d_name,
							O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
				if (sub >= 0) {
					free_initramfs_dir(sub, dev_maj, dev_min);
					s_close(sub);
				}
				s_unlinkat(dirfd, d->d_name, AT_REMOVEDIR);
			} else {
				s_unlinkat(dirfd, d->d_name, 0);
			}
		}
	}
}

/* --- Streaming newc CPIO unpacker (corrupt-root recovery path only) --- */
enum cpio_state {
	CPIO_HDR,
	CPIO_NAME,
	CPIO_NAME_PAD,
	CPIO_DATA,
	CPIO_DATA_PAD,
	CPIO_DONE
};

struct cpio_unpacker {
	enum cpio_state state;
	uint8_t hdr[110];
	size_t hdr_pos;
	char name[512];
	size_t name_len;
	size_t name_pos;
	size_t pad_left;
	uint32_t mode;
	uint32_t file_size;
	uint32_t data_pos;
	int out_fd;
	char link_target[512];
};

static uint32_t parse_hex8(const uint8_t *p)
{
	uint32_t v = 0;
	for (int i = 0; i < 8; i++) {
		uint8_t c = p[i];
		v <<= 4;
		if (c >= '0' && c <= '9')
			v |= (uint32_t)(c - '0');
		else if (c >= 'a' && c <= 'f')
			v |= (uint32_t)(c - 'a' + 10);
		else if (c >= 'A' && c <= 'F')
			v |= (uint32_t)(c - 'A' + 10);
	}
	return v;
}

static void mkdir_parents(const char *path)
{
	char tmp[512];
	size_t len = s_strlen(path);
	if (len >= sizeof(tmp))
		return;
	memcpy(tmp, path, len + 1);
	for (size_t i = 1; i < len; i++) {
		if (tmp[i] == '/') {
			tmp[i] = '\0';
			s_mkdirat(AT_FDCWD, tmp, 0755);
			tmp[i] = '/';
		}
	}
}

static const char *clean_path(const char *p)
{
	while (p[0] == '.' && p[1] == '/')
		p += 2;
	while (p[0] == '/')
		p++;
	return p;
}

static bool cpio_begin_entry(struct cpio_unpacker *u)
{
	const char *path = clean_path(u->name);
	if (s_streq(path, "TRAILER!!!")) {
		u->state = CPIO_DONE;
		return true;
	}
	if (!path[0] || s_streq(path, ".") || s_streq(path, "init")) {
		u->out_fd = -1;
		return true;
	}
	uint32_t type = u->mode & S_IFMT;
	int perm = (int)(u->mode & 07777);
	mkdir_parents(path);
	if (type == S_IFDIR) {
		s_mkdirat(AT_FDCWD, path, perm);
		s_fchmodat(AT_FDCWD, path, perm);
		u->out_fd = -1;
	} else if (type == S_IFREG) {
		s_unlinkat(AT_FDCWD, path, 0);
		u->out_fd = (int)s_openat(AT_FDCWD, path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, perm);
		if (u->out_fd >= 0)
			s_fchmodat(AT_FDCWD, path, perm);
	} else {
		u->out_fd = -1;
	}
	return true;
}

static void cpio_finish_entry(struct cpio_unpacker *u)
{
	if (u->out_fd >= 0) {
		s_close(u->out_fd);
		u->out_fd = -1;
	}
	if ((u->mode & S_IFMT) == S_IFLNK) {
		const char *path = clean_path(u->name);
		if (path[0] && !s_streq(path, "init") && u->file_size < sizeof(u->link_target)) {
			u->link_target[u->file_size] = '\0';
			s_unlinkat(AT_FDCWD, path, 0);
			s_symlinkat(u->link_target, AT_FDCWD, path);
		}
	}
}

static bool cpio_feed(struct cpio_unpacker *u, const uint8_t *buf, size_t len)
{
	size_t pos = 0;
	while (pos < len && u->state != CPIO_DONE) {
		if (u->state == CPIO_HDR) {
			size_t take = min(110 - u->hdr_pos, len - pos);
			memcpy(u->hdr + u->hdr_pos, buf + pos, take);
			u->hdr_pos += take;
			pos += take;
			if (u->hdr_pos == 110) {
				if (memcmp(u->hdr, "070701", 6) != 0 && memcmp(u->hdr, "070702", 6) != 0)
					return false;
				u->mode = parse_hex8(u->hdr + 14);
				u->file_size = parse_hex8(u->hdr + 54);
				u->name_len = parse_hex8(u->hdr + 94);
				if (u->name_len == 0 || u->name_len >= sizeof(u->name))
					return false;
				u->name_pos = 0;
				u->data_pos = 0;
				u->hdr_pos = 0;
				u->state = CPIO_NAME;
			}
		} else if (u->state == CPIO_NAME) {
			size_t take = min(u->name_len - u->name_pos, len - pos);
			memcpy(u->name + u->name_pos, buf + pos, take);
			u->name_pos += take;
			pos += take;
			if (u->name_pos == u->name_len) {
				u->name[u->name_len - 1] = '\0';
				size_t after_name = (110 + u->name_len) & 3;
				u->pad_left = after_name ? (4 - after_name) : 0;
				if (!cpio_begin_entry(u))
					return false;
				if (u->state == CPIO_DONE)
					break;
				u->state = u->pad_left ? CPIO_NAME_PAD : (u->file_size ? CPIO_DATA : CPIO_HDR);
				if (u->state == CPIO_HDR)
					cpio_finish_entry(u);
			}
		} else if (u->state == CPIO_NAME_PAD) {
			size_t take = min(u->pad_left, len - pos);
			u->pad_left -= take;
			pos += take;
			if (u->pad_left == 0) {
				u->state = u->file_size ? CPIO_DATA : CPIO_HDR;
				if (u->state == CPIO_HDR)
					cpio_finish_entry(u);
			}
		} else if (u->state == CPIO_DATA) {
			size_t take = min((size_t)(u->file_size - u->data_pos), len - pos);
			if (u->out_fd >= 0) {
				if (!write_all(u->out_fd, buf + pos, take))
					return false;
			} else if ((u->mode & S_IFMT) == S_IFLNK &&
				   u->data_pos + take < sizeof(u->link_target)) {
				memcpy(u->link_target + u->data_pos, buf + pos, take);
			}
			u->data_pos += (uint32_t)take;
			pos += take;
			if (u->data_pos == u->file_size) {
				cpio_finish_entry(u);
				size_t rem = u->file_size & 3;
				u->pad_left = rem ? (4 - rem) : 0;
				u->state = u->pad_left ? CPIO_DATA_PAD : CPIO_HDR;
			}
		} else if (u->state == CPIO_DATA_PAD) {
			size_t take = min(u->pad_left, len - pos);
			u->pad_left -= take;
			pos += take;
			if (u->pad_left == 0)
				u->state = CPIO_HDR;
		}
	}
	return true;
}

static bool unpack_rescue_xz(void)
{
	int fd = (int)s_openat(AT_FDCWD, "/rescue.cpio.xz", O_RDONLY | O_CLOEXEC, 0);
	if (fd < 0)
		return false;
	xz_crc32_init();
	struct xz_dec *dec = xz_dec_init(XZ_DYNALLOC, 16U << 20);
	if (!dec) {
		s_close(fd);
		return false;
	}
	uint8_t *in_buf = boot_alloc(16384);
	uint8_t *out_buf = boot_alloc(16384);
	if (!in_buf || !out_buf) {
		boot_free(in_buf);
		boot_free(out_buf);
		xz_dec_end(dec);
		s_close(fd);
		return false;
	}
	struct xz_buf b = {
		.in = in_buf, .in_pos = 0, .in_size = 0,
		.out = out_buf, .out_pos = 0, .out_size = 16384,
	};
	struct cpio_unpacker u;
	memset(&u, 0, sizeof(u));
	u.out_fd = -1;
	bool ok = false;
	for (;;) {
		if (b.in_pos == b.in_size) {
			long n = s_read(fd, in_buf, 16384);
			if (n < 0)
				break;
			b.in_pos = 0;
			b.in_size = (size_t)n;
		}
		b.out_pos = 0;
		enum xz_ret ret = xz_dec_run(dec, &b);
		if (b.out_pos > 0 && !cpio_feed(&u, out_buf, b.out_pos))
			break;
		if (ret == XZ_STREAM_END) {
			ok = (u.state == CPIO_DONE);
			break;
		}
		if (ret != XZ_OK && ret != XZ_UNSUPPORTED_CHECK)
			break;
	}
	if (u.out_fd >= 0)
		s_close(u.out_fd);
	boot_free(in_buf);
	boot_free(out_buf);
	xz_dec_end(dec);
	s_close(fd);
	return ok;
}

static void sleep_forever(void)
{
	struct timespec32 ts = { .tv_sec = 60, .tv_nsec = 0 };
	for (;;)
		sys2(NR_NANOSLEEP, (long)&ts, 0);
}

void bootstrap_main(void)
{
	s_mount("none", "/dev", "devtmpfs", 0, NULL);
	s_mount("none", "/proc", "proc", 0, NULL);
	s_mount("none", "/sys", "sysfs", 0, NULL);
	s_mount("none", "/run", "tmpfs", MS_NOSUID | MS_NODEV, "mode=0755,size=8m");
	s_mount("none", "/tmp", "tmpfs", 0, "mode=1777,size=24m");
	s_mkdirat(AT_FDCWD, "/dev/pts", 0755);
	s_mkdirat(AT_FDCWD, "/run/log", 0755);
	s_mkdirat(AT_FDCWD, "/run/q2", 0755);
	s_mkdirat(AT_FDCWD, "/newroot", 0755);
	bootmark("bootstrap-filesystems-ready");

	s_mount("none", "/dev/pts", "devpts", 0, NULL);
	int tty = (int)s_openat(AT_FDCWD, "/dev/ttyS3", O_RDWR, 0);
	if (tty >= 0) {
		s_dup2(tty, 0);
		s_dup2(tty, 1);
		s_dup2(tty, 2);
		if (tty > 2)
			s_close(tty);
	}
	s_sethostname("q2-install-rescue", 17);
	s_umask(0077);

	char root_dev[32];
	bool has_root = find_rootfs_dev(root_dev, sizeof(root_dev));
	bootmark("bootstrap-root-mount-begin");

	int mfd = (int)s_openat(AT_FDCWD, "/sys/module/mtdblock_skipbad/parameters/multi",
				O_WRONLY | O_CLOEXEC, 0);
	if (mfd >= 0) {
		s_write(mfd, "1\n", 2);
		s_close(mfd);
	}

	struct statx_buf st;
	if (has_root &&
	    s_statx(AT_FDCWD, root_dev, 0, STATX_TYPE, &st) == 0 &&
	    (st.stx_mode & S_IFMT) == S_IFBLK &&
	    s_mount(root_dev, "/newroot", "squashfs", MS_RDONLY, NULL) == 0 &&
	    s_faccessat(AT_FDCWD, "/newroot/sbin/q2-installed-init", X_OK) == 0) {
		bootmark("bootstrap-root-mounted");
		bootmark("bootstrap-switch-root-begin");

		static const char *const mounts[5] = { "dev", "proc", "sys", "run", "tmp" };
		int moved = 0;
		for (int i = 0; i < 5; i++) {
			char src[16], dst[32];
			size_t n = s_strlen(mounts[i]);
			src[0] = '/';
			memcpy(src + 1, mounts[i], n + 1);
			memcpy(dst, "/newroot/", 9);
			memcpy(dst + 9, mounts[i], n + 1);
			if (s_mount(src, dst, NULL, MS_MOVE, NULL) != 0)
				break;
			moved++;
		}
		if (moved == 5) {
			struct statx_buf root_st;
			if (s_statx(AT_FDCWD, "/", 0, STATX_TYPE, &root_st) == 0) {
				int rfd = (int)s_openat(AT_FDCWD, "/", O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0);
				if (rfd >= 0) {
					free_initramfs_dir(rfd, root_st.stx_dev_major, root_st.stx_dev_minor);
					s_close(rfd);
				}
			}
			if (s_chdir("/newroot") == 0 &&
			    s_mount(".", "/", NULL, MS_MOVE, NULL) == 0 &&
			    s_chroot(".") == 0 &&
			    s_chdir("/") == 0) {
				preattach_userdata_ubi();
				prewarm_root_files();
				char *const argv[] = { "/sbin/q2-installed-init", NULL };
				char *const envp[] = { "PATH=/bin:/sbin:/usr/bin:/usr/sbin", NULL };
				s_execve("/sbin/q2-installed-init", argv, envp);
			}
		} else {
			for (int i = moved - 1; i >= 0; i--) {
				char src[16], dst[32];
				size_t n = s_strlen(mounts[i]);
				src[0] = '/';
				memcpy(src + 1, mounts[i], n + 1);
				memcpy(dst, "/newroot/", 9);
				memcpy(dst + 9, mounts[i], n + 1);
				s_mount(dst, src, NULL, MS_MOVE, NULL);
			}
		}
	}

	/* Corrupt/missing root recovery: unpack /rescue.cpio.xz and hand off. */
	bootmark("bootstrap-root-failed");
	s_umask(0022);
	if (unpack_rescue_xz()) {
		s_unlinkat(AT_FDCWD, "/rescue.cpio.xz", 0);
		s_umask(0077);
		char *const argv[] = { "/bin/sh", "/sbin/rescue-init", NULL };
		char *const envp[] = { "PATH=/bin:/sbin:/usr/bin:/usr/sbin", NULL };
		s_execve("/bin/sh", argv, envp);
	}
	s_write(1, "Q2_INSTALL_ROOT_FAILED\n", 23);
	sleep_forever();
}

__asm__(
	".section .text.__start,\"ax\",@progbits\n\t"
	".globl __start\n\t"
	".type __start, @function\n"
	"__start:\n\t"
	".set push\n\t"
	".set noreorder\n\t"
	"and $sp, $sp, -8\n\t"
	"addiu $sp, $sp, -16\n\t"
	"la $t9, bootstrap_main\n\t"
	"jalr $t9\n\t"
	"nop\n\t"
	"li $v0, 4246\n\t"
	"li $a0, 1\n\t"
	"syscall\n\t"
	"1: b 1b\n\t"
	"nop\n\t"
	".set pop\n\t"
	".size __start, .-__start\n\t"
);
