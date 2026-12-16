/* SPDX-License-Identifier: GPL-2.0-or-later */
/* FS5 QEMU guest utility. Fixed, read-only ROM source; virtual NAND only.
 * ARM Linux EABI syscalls avoid requiring proprietary libc or a sysroot.
 * The FS5 kernel's read(/dev/mem) rejects PA < 0x80000000; mmap is required.
 */
typedef unsigned int u32;
#define SOURCE_PA 0x40000000u
#define IMAGE_BYTES 506462208u
#define CHUNK_BYTES 1048576u
static u32 verify_buffer[CHUNK_BYTES / sizeof(u32)];

static long call6(long nr, long a, long b, long c, long d, long e, long f)
{
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r3 __asm__("r3") = d;
    register long r4 __asm__("r4") = e;
    register long r5 __asm__("r5") = f;
    register long r7 __asm__("r7") = nr;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3),
                     "r"(r4), "r"(r5), "r"(r7) : "memory", "cc");
    return r0;
}
static long write_fd(long fd, const void *buf, u32 size)
{ return call6(4, fd, (long)buf, size, 0, 0, 0); }
static long open_ro(const char *name)
{ return call6(5, (long)name, 0, 0, 0, 0, 0); }
static long close_fd(long fd)
{ return call6(6, fd, 0, 0, 0, 0, 0); }
static int same(const char *a, const char *b)
{
    while (*a && *a == *b) { a++; b++; }
    return *a == *b;
}
static void say(const char *message)
{
    u32 length = 0;
    while (message[length]) length++;
    while (length) {
        long n = write_fd(1, message, length);
        if (n == -4) continue;
        if (n <= 0) return;
        message += n;
        length -= n;
    }
}
static int error(const char *message)
{ say("FS5_COPY_FAILED: "); say(message); say("\n"); return 1; }
static long map_rom(long fd, u32 offset)
{
    /* mmap2: PROT_READ, MAP_SHARED, offset in 4096-byte pages. */
    return call6(192, 0, CHUNK_BYTES, 1, 1, fd,
                 (SOURCE_PA + offset) >> 12);
}
static int bad_map(long address)
{ return (u32)address >= (u32)-4095; }
static long unmap_rom(long address)
{ return call6(91, address, CHUNK_BYTES, 0, 0, 0, 0); }
static int marker_present(void)
{
    static char command[4096];
    const char marker[] = "fs5.provision=logical";
    long fd = open_ro("/proc/cmdline");
    if (fd < 0) return 0;
    long size = call6(3, fd, (long)command, sizeof(command) - 1, 0, 0, 0);
    close_fd(fd);
    if (size <= 0) return 0;
    for (long i = 0; i < size; i++) {
        long j = 0;
        if (i && command[i - 1] != ' ') continue;
        while (marker[j] && i + j < size && command[i + j] == marker[j]) j++;
        if (!marker[j] && (i + j == size || command[i + j] == ' ' ||
                          command[i + j] == '\n')) return 1;
    }
    return 0;
}
int main_entry(long *initial_stack)
{
    long argc = initial_stack[0];
    char **argv = (char **)(initial_stack + 1);
    if (argc != 2 || (!same(argv[1], "--check") && !same(argv[1], "--copy")))
        return error("usage: fs5copy --check | --copy (QEMU guest only)");
    if (!marker_present()) return error("missing QEMU provisioning marker");
    long source = open_ro("/dev/mem");
    if (source < 0) return error("open provision ROM");
    long mapping = map_rom(source, 0);
    if (bad_map(mapping)) { close_fd(source); return error("mmap provision ROM"); }
    const volatile unsigned char *header = (const volatile unsigned char *)mapping;
    const char signature[] = "82461.00";
    for (u32 i = 0; i < 8; i++) {
        if (header[i] != (unsigned char)signature[i]) {
            unmap_rom(mapping); close_fd(source);
            return error("ROM is not Sony SDM 1.00");
        }
    }
    if (same(argv[1], "--check")) {
        long status = unmap_rom(mapping);
        long closed = close_fd(source);
        if (status || closed) return error("close provision ROM");
        say("FS5_PROVISION_ROM_OK\n");
        return 0;
    }
    /* No path argument: the guest script verifies whole-device geometry first. */
    long target = call6(5, (long)"/dev/nflasha", 1, 0, 0, 0, 0);
    if (target < 0) {
        unmap_rom(mapping); close_fd(source); return error("open virtual NAND");
    }
    for (u32 offset = 0; offset < IMAGE_BYTES; offset += CHUNK_BYTES) {
        if (offset) {
            mapping = map_rom(source, offset);
            if (bad_map(mapping)) {
                close_fd(target); close_fd(source); return error("mmap copy window");
            }
        }
        u32 copied = 0;
        while (copied < CHUNK_BYTES) {
            long n = write_fd(target, (const char *)mapping + copied, CHUNK_BYTES - copied);
            if (n == -4) continue;
            if (n <= 0 || (u32)n > CHUNK_BYTES - copied) {
                unmap_rom(mapping); close_fd(target); close_fd(source);
                return error("virtual NAND write");
            }
            copied += n;
        }
        if (unmap_rom(mapping)) {
            close_fd(target); close_fd(source); return error("unmap copy window");
        }
        if ((offset / CHUNK_BYTES + 1) % 32 == 0) say("FS5_NAND_COPY_PROGRESS\n");
    }
    long synced = call6(118, target, 0, 0, 0, 0, 0); /* fsync */
    /* BLKFLSBUF flushes and invalidates the block cache so verification
     * reaches the NAND backend instead of reusing pages just written. */
    long invalidated = synced ? -1 : call6(54, target, 0x1261, 0, 0, 0, 0);
    long closed = close_fd(target);
    if (synced || invalidated || closed) {
        close_fd(source); return error("flush and invalidate virtual NAND cache");
    }
    say("FS5_NAND_COPY_BYTES=506462208\n");
    target = open_ro("/dev/nflasha");
    if (target < 0) { close_fd(source); return error("open virtual NAND for verification"); }
    for (u32 offset = 0; offset < IMAGE_BYTES; offset += CHUNK_BYTES) {
        mapping = map_rom(source, offset);
        if (bad_map(mapping)) {
            close_fd(target); close_fd(source); return error("mmap verification window");
        }
        u32 received = 0;
        while (received < CHUNK_BYTES) {
            long n = call6(3, target, (long)((char *)verify_buffer + received),
                           CHUNK_BYTES - received, 0, 0, 0);
            if (n == -4) continue;
            if (n <= 0 || (u32)n > CHUNK_BYTES - received) {
                unmap_rom(mapping); close_fd(target); close_fd(source);
                return error("virtual NAND verification read");
            }
            received += n;
        }
        const u32 *expected = (const u32 *)mapping;
        for (u32 i = 0; i < CHUNK_BYTES / sizeof(u32); i++) {
            if (verify_buffer[i] != expected[i]) {
                unmap_rom(mapping); close_fd(target); close_fd(source);
                return error("virtual NAND readback mismatch");
            }
        }
        if (unmap_rom(mapping)) {
            close_fd(target); close_fd(source); return error("unmap verification window");
        }
        if ((offset / CHUNK_BYTES + 1) % 32 == 0) say("FS5_NAND_VERIFY_PROGRESS\n");
    }
    closed = close_fd(target);
    long source_closed = close_fd(source);
    if (closed || source_closed) return error("close verification files");
    say("FS5_NAND_VERIFY_BYTES=506462208\n");
    return 0;
}
__asm__(".global _start\n"
        ".type _start,%function\n"
        "_start:\n"
        "mov r0, sp\n"
        "bl main_entry\n"
        "mov r7, #1\n"
        "svc 0\n"
        "b .\n");
