/* Fast boot clock floor and RTC trust checks without shell/date/hwclock forks.
 * Preserves exact semantics of S02q2-clock and S25q2-clock-trust.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/rtc.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static int read_text(const char *path, char *buf, size_t cap)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0)
		return -1;
	ssize_t n = read(fd, buf, cap - 1);
	close(fd);
	if (n < 0)
		return -1;
	buf[n] = '\0';
	while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == '\r'))
		buf[--n] = '\0';
	return (int)n;
}

static int parse_epoch(const char *s, int64_t *out)
{
	if (!s || !*s)
		return -1;
	for (const char *p = s; *p; p++) {
		if (*p < '0' || *p > '9')
			return -1;
	}
	errno = 0;
	char *end = NULL;
	unsigned long long v = strtoull(s, &end, 10);
	if (errno || !end || *end != '\0')
		return -1;
	*out = (int64_t)v;
	return 0;
}

static int write_status(const char *value)
{
	const char *tmp = "/run/q2/clock-status.new";
	const char *dst = "/run/q2/clock-status";
	int fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
	if (fd < 0)
		return -1;
	size_t len = strlen(value);
	ssize_t n = write(fd, value, len);
	int rc = close(fd);
	if (n != (ssize_t)len || rc != 0) {
		unlink(tmp);
		return -1;
	}
	return rename(tmp, dst);
}

static int rtc_readable(void)
{
	int fd = open("/dev/rtc0", O_RDONLY | O_CLOEXEC);
	if (fd < 0)
		return 0;
	struct rtc_time tm;
	int ok = ioctl(fd, RTC_RD_TIME, &tm) == 0;
	close(fd);
	return ok;
}

static int is_regular_file(const char *path)
{
	struct stat st;
	return stat(path, &st) == 0 && S_ISREG(st.st_mode);
}

static int do_floor(void)
{
	(void)mkdir("/run/q2", 0700);
	char buf[64];
	int64_t floor_epoch = 0;
	if (read_text("/etc/q2-build-epoch", buf, sizeof(buf)) <= 0 ||
	    parse_epoch(buf, &floor_epoch) != 0)
		return 1;
	time_t now = time(NULL);
	if (now == (time_t)-1)
		return 1;
	if ((int64_t)now < floor_epoch) {
		struct timespec ts = { .tv_sec = (time_t)floor_epoch, .tv_nsec = 0 };
		if (clock_settime(CLOCK_REALTIME, &ts) != 0)
			return 1;
		return write_status("build-floor-unsynchronized\n") == 0 ? 0 : 1;
	}
	return write_status("rtc-or-system\n") == 0 ? 0 : 1;
}

static int do_trust(void)
{
	char status[64];
	if (read_text("/run/q2/clock-status", status, sizeof(status)) <= 0)
		return 0;
	if (strcmp(status, "rtc-or-system") != 0)
		return 0;
	if (is_regular_file("/state/trust/network-ntp-rtc") && rtc_readable()) {
		(void)write_status("network-ntp-rtc\n");
		return 0;
	}
	if (!is_regular_file("/state/trust/clock-epoch"))
		return 0;
	char buf[64];
	int64_t epoch = 0;
	if (read_text("/state/trust/clock-epoch", buf, sizeof(buf)) <= 0 ||
	    parse_epoch(buf, &epoch) != 0)
		return 0;
	time_t now = time(NULL);
	if (now != (time_t)-1 && rtc_readable() && (int64_t)now >= epoch)
		(void)write_status("trusted-rtc\n");
	return 0;
}

static void bootmark(const char *stage)
{
	struct stat st;
	if (lstat("/run/q2/boot-times", &st) == 0) {
		if (!S_ISREG(st.st_mode) || st.st_size >= 65408)
			return;
	}
	char up[64];
	if (read_text("/proc/uptime", up, sizeof(up)) <= 0)
		return;
	char *sp = strchr(up, ' ');
	if (sp)
		*sp = '\0';
	int fd = open("/run/q2/boot-times", O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW | O_CLOEXEC, 0600);
	if (fd < 0)
		return;
	char line[128];
	int len = snprintf(line, sizeof(line), "%s %s\n", up, stage);
	if (len > 0 && len < (int)sizeof(line)) {
		ssize_t nw = write(fd, line, (size_t)len);
		(void)nw;
	}
	close(fd);
}

int main(int argc, char **argv)
{
	if (argc != 2)
		return 2;
	if (strcmp(argv[1], "floor") == 0)
		return do_floor();
	if (strcmp(argv[1], "trust") == 0)
		return do_trust();
	if (strcmp(argv[1], "boot") == 0) {
		int rc = do_floor();
		if (rc != 0)
			return rc;
		return do_trust();
	}
	if (strcmp(argv[1], "boot-marked") == 0) {
		bootmark("clock-floor-begin");
		int rc = do_floor();
		bootmark("clock-floor-returned");
		if (rc != 0)
			return rc;
		bootmark("clock-trust-begin");
		rc = do_trust();
		bootmark("clock-trust-returned");
		bootmark("clock-services-complete");
		return rc;
	}
	return 2;
}
