/* SPDX-License-Identifier: 0BSD */
/* Minimal freestanding configuration for XZ Embedded inside Q2 bootstrap-init. */
#ifndef XZ_CONFIG_H
#define XZ_CONFIG_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define XZ_DEC_DYNALLOC
#define XZ_DEC_ANY_CHECK

void *boot_alloc(size_t size);
void boot_free(void *ptr);
void *memcpy(void *dst, const void *src, size_t n);
void *memmove(void *dst, const void *src, size_t n);
void *memset(void *dst, int c, size_t n);
int memcmp(const void *a, const void *b, size_t n);

#define kmalloc(size, flags) boot_alloc(size)
#define kmalloc_obj(x) boot_alloc(sizeof(x))
#define kfree(ptr) boot_free(ptr)
#define vmalloc(size) boot_alloc(size)
#define vfree(ptr) boot_free(ptr)

#define memeq(a, b, size) (memcmp((a), (b), (size)) == 0)
#define memzero(buf, size) memset((buf), 0, (size))

#ifndef min
#define min(x, y) ((x) < (y) ? (x) : (y))
#endif
#define min_t(type, x, y) min((type)(x), (type)(y))

#ifndef __always_inline
#define __always_inline inline __attribute__((__always_inline__))
#endif
#ifndef always_inline
#define always_inline inline __attribute__((__always_inline__))
#endif
#ifndef fallthrough
#define fallthrough __attribute__((fallthrough))
#endif

static inline uint32_t get_unaligned_le32(const void *p)
{
	const uint8_t *b = (const uint8_t *)p;
	return (uint32_t)b[0] | ((uint32_t)b[1] << 8) |
	       ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
}

#define get_le32(p) get_unaligned_le32(p)

#include "xz.h"

#endif
