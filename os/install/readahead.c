/* Single-process startup page-cache warmer for immutable installed roots.
 * Replaces repeated `nice -n 10 dd` + `cat` forks without writing to /dev/null.
 *
 * Usage:
 *   q2-readahead [-n NICE] [-b BLOCK] [-r FILE SKIP:COUNT ...] [-- FILE ...]
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static uint8_t buf[131072];

static void drain_range(int fd, off_t off, uint64_t remaining)
{
	while (remaining > 0) {
		size_t want = remaining > sizeof(buf) ? sizeof(buf) : (size_t)remaining;
		ssize_t n = pread(fd, buf, want, off);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			break;
		}
		if (n == 0)
			break;
		off += n;
		remaining -= (uint64_t)n;
	}
}

static void drain_file(const char *path)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0)
		return;
	struct stat st;
	if (fstat(fd, &st) == 0 && S_ISREG(st.st_mode) && st.st_size > 0)
		drain_range(fd, 0, (uint64_t)st.st_size);
	close(fd);
}

static int parse_u64(const char *s, uint64_t *out)
{
	if (!s || !*s)
		return -1;
	char *end = NULL;
	errno = 0;
	unsigned long long v = strtoull(s, &end, 10);
	if (errno || !end || *end != '\0')
		return -1;
	*out = (uint64_t)v;
	return 0;
}

int main(int argc, char **argv)
{
	uint64_t block = 131072;
	int i = 1;

	while (i < argc) {
		if (strcmp(argv[i], "--") == 0) {
			i++;
			break;
		}
		if (strcmp(argv[i], "-n") == 0 && i + 1 < argc) {
			errno = 0;
			int inc = atoi(argv[i + 1]);
			if (nice(inc) == -1 && errno != 0)
				(void)0;
			i += 2;
			continue;
		}
		if (strcmp(argv[i], "-b") == 0 && i + 1 < argc) {
			uint64_t b = 0;
			if (parse_u64(argv[i + 1], &b) == 0 && b > 0)
				block = b;
			i += 2;
			continue;
		}
		if (strcmp(argv[i], "-r") == 0 && i + 1 < argc) {
			const char *path = argv[i + 1];
			i += 2;
			int fd = open(path, O_RDONLY | O_CLOEXEC);
			while (i < argc && strcmp(argv[i], "--") != 0 && argv[i][0] != '-') {
				const char *spec = argv[i++];
				const char *colon = strchr(spec, ':');
				if (!colon || fd < 0)
					continue;
				char skip_s[32];
				size_t slen = (size_t)(colon - spec);
				if (slen == 0 || slen >= sizeof(skip_s))
					continue;
				memcpy(skip_s, spec, slen);
				skip_s[slen] = '\0';
				uint64_t skip = 0, count = 0;
				if (parse_u64(skip_s, &skip) == 0 && parse_u64(colon + 1, &count) == 0 && count > 0)
					drain_range(fd, (off_t)(skip * block), count * block);
			}
			if (fd >= 0)
				close(fd);
			continue;
		}
		break;
	}

	for (; i < argc; i++)
		drain_file(argv[i]);
	return 0;
}
