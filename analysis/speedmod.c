/* TTArtisan 35/1.8 II lens mod "speed1": focus moves that obey the camera.
 *
 * Replaces the two focus motor() calls of the main loop. Compared with stock:
 *   - the camera speed word (protocol code 0x54) selects the step period
 *   - a new target is taken over between chunks (~20 ms) instead of after the move
 *   - no 22 ms sync wait before each move
 * Without a valid speed word (or with 0x7fff) the stock routine runs unchanged.
 * Freestanding Thumb-2, soft float ABI, no globals: only firmware calls and RAM.
 */
#include <stdint.h>

#define U8(a)  (*(volatile uint8_t *)(a))
#define U16(a) (*(volatile uint16_t *)(a))
#define U32(a) (*(volatile uint32_t *)(a))

#define SPEEDVAR   0x20000C00u   /* MAGIC | speed word, written by the capture hook */
#define MAGIC      0xA55A0000u
#define POS        0x20000540u   /* current position word, position = >> 16 */
#define TGT_ACTIVE 0x20000548u   /* target of the running move */
#define TGT_NEW    0x2000054Cu   /* last committed target */
#define ACCUM      0x20000550u   /* motor units not yet converted into POS */
#define SIGN       0x20000558u
#define MOVING     0x20000568u
#define STOP_REQ   0x2000056Au
#define AP_DONE    0x20000530u   /* aperture value reached */
#define AP_GOAL    0x20000534u
#define AP_WANTED  0x20000536u
#define AP_BUSY    0x20000538u
#define AP_TABLE   ((const volatile int16_t *)0x200003AAu)
#define AP_EVENT   0x2000046Cu
#define GPIOA      0x40010800u

/* firmware routines (addresses in speedmod.ld) */
extern uint32_t fw_reg_read(uint32_t reg);                  /* motor driver */
extern void fw_reg_write(uint32_t reg, uint32_t value);
extern void fw_vd(int level);
extern void fw_delay_us(uint32_t us);
extern double fw_conv(int from, int to, int zone);          /* (from - to) in motor units */
extern int fw_d2iz(double v);
extern double fw_i2d(int v);
extern double fw_dadd(double a, double b);
extern int fw_stop_abort(int motor, int dir);
extern void fw_pos_update(void);
extern void fw_gpio_write(uint32_t port, uint32_t pin, int level);
extern void fw_motor(int motor, int steps, int dir, int speed);

union dbl { double d; uint32_t w[2]; };

/* position word -> the continuous scale fw_conv() expects (same as the main loop) */
static int enc(uint32_t word)
{
    uint32_t p = word >> 16;

    if ((p & 0x0F00) == 0x0F00 || (p & 0xF000) == 0xF000)
        return p > 0xFF88 ? (int)(p & 0xFF) : 0x88;
    return p >= 0x655 ? 0x755 : (int)p + 0x100;
}

static int conv_q8(int from, int to)
{
    union dbl v;

    v.d = fw_conv(from, to, 0);
    if (v.w[1] & 0x7FF00000)
        v.w[1] += 8u << 20;              /* * 256 */
    return fw_d2iz(v.d);
}

/* step period (8 us units per PSUM step) for a speed in camera units per second */
static uint32_t period_for(uint32_t speed)
{
    int at = enc(U32(POS));

    if (at > 0x755 - 16)
        at = 0x755 - 16;
    int k = conv_q8(at + 16, at) >> 8;   /* motor units per 16 camera units */
    if (k < 0)
        k = -k;
    if (k < 8)
        k = 8;
    uint32_t p = 4000000u / (speed * (uint32_t)k);
    return p < 15 ? 15 : p > 4000 ? 4000 : p;
}

static void segment(uint32_t psum, uint32_t period, int dir, uint32_t margin)
{
    uint32_t ctl = fw_reg_read(0x24);

    fw_reg_write(0x25, period * 32 / (3u << ((ctl >> 12) & 3)));      /* INTCT */
    fw_reg_write(0x24, (ctl & 0xF800) | 0x400 | ((uint32_t)dir << 8) | psum);
    fw_vd(1);
    fw_vd(0);
    fw_delay_us(psum * period * 8 + margin);
}

static uint32_t at_least(uint32_t a, uint32_t b)
{
    return a > b ? a : b;
}

/* aperture requests would otherwise wait until a long slow focus move ends */
static void service_aperture(int dir)
{
    uint16_t wanted = U16(AP_WANTED), done = U16(AP_DONE);

    if (wanted == done)
        return;
    U16(AP_GOAL) = wanted;
    int d = AP_TABLE[(wanted & 0xFFF) >> 6] - AP_TABLE[(done & 0xFFF) >> 6];

    /* focus PSUM = 0 (coils stay on), latched by the aperture move's first VD */
    fw_reg_write(0x24, (fw_reg_read(0x24) & 0xF800) | 0x400 | ((uint32_t)dir << 8));
    U8(AP_BUSY) = 1;
    U8(MOVING) = 0;                      /* selects the aperture path of fw_motor */
    if (d < 0)
        fw_motor(1, -d, 0, 0x1FA4);
    else if (d > 0)
        fw_motor(1, d, 1, 0x1FA4);
    U8(AP_BUSY) = 0;
    U16(AP_DONE) = U16(AP_GOAL);
    U8(AP_EVENT) = 1;
    U8(MOVING) = 1;
    fw_gpio_write(GPIOA, 0x200, 0);      /* focus is still busy */
}

/* speed word from the camera; >= 0x7FFF or 0 means "use the stock routine" */
__attribute__((unused)) static uint32_t cam_speed(void)
{
    uint32_t v = U32(SPEEDVAR);

#ifdef PROBE
    /* diagnostic: never received -> 40, word 0 or 0x7fff -> 150, otherwise 10 x word (stock from 3277 up) */
    if ((v & 0xFFFF0000u) != MAGIC)
        return 40;
    v &= 0xFFFF;
    if (v == 0 || v >= 0x7FFF)
        return 150;
    return v * 10 >= 0x7FFF ? 0x7FFF : v * 10;
#else
    return v ^ MAGIC;
#endif
}

__attribute__((section(".text.entry")))
void focus_move(int motor, int steps, int dir, int stock_speed)
{
#ifdef FORCE_SPEED
    uint32_t speed = FORCE_SPEED;    /* test build: every move crawls, whatever the camera says */
    (void)stock_speed;
#else
    uint32_t speed = cam_speed();
#endif

    if (speed == 0 || speed >= 0x7FFF) {
        fw_motor(motor, steps, dir, stock_speed);
        return;
    }

    int rem = (dir ? -steps : steps) * 256;          /* motor units, Q8, signed */
    uint32_t tgt = U32(TGT_ACTIVE);
    int last = -1, fast = 0, pending = 0;            /* motor units not yet booked */
    uint32_t duty = ((fw_reg_read(0x20) >> 8) & 0x1F) * 8;

    fw_reg_write(0x23, duty | duty << 8);

    for (;;) {
        uint32_t next = U32(TGT_NEW);
        if ((next >> 16) != (tgt >> 16)) {           /* retarget */
            rem += conv_q8(enc(tgt), enc(next));
            tgt = next;
            U32(TGT_ACTIVE) = next;
        }
#ifndef FORCE_SPEED
        uint32_t now = cam_speed();
        if (now != 0 && now < 0x7FFF)
            speed = now;
#endif
        service_aperture(last > 0);

        uint32_t n = (uint32_t)(rem < 0 ? -rem : rem) >> 9;   /* PSUM steps left */
        if (!n)
            break;
        int d = rem < 0;
        if (d != last) {
            if (last >= 0)
                fw_delay_us(3000);                   /* settle before reversing */
            last = d;
            fast = 0;
        }
        uint32_t p = period_for(speed);
        if (p < 115 && n <= 100 && !fast)
            p = 115;                                 /* stock: short moves are slow */

        uint32_t moved = 0;
        U8(SIGN) = d ? 0xFF : 1;
        if (p < 115) {
            if (n > 7) {                             /* stock ramp, never above p */
                fast = 1;
                segment(1, at_least(p, 128), d, 0);
                segment(2, at_least(p, 64), d, 0);
                segment(4, at_least(p, 32), d, 0);
                moved = 7;
                n -= 7;
            } else {
                p = 115;
            }
        }
        uint32_t psum = 2500 / p;                    /* ~20 ms per chunk */
        if (psum > 248)
            psum = 248;
        if (!psum)
            psum = 1;
        if (psum > n)
            psum = n;
        segment(psum, p, d, 800);
        moved += psum;

        int units = (int)(moved * 2);
        if (d)
            units = -units;
        rem -= units * 256;
        pending += units;

        /* fw_pos_update() drops amounts below one camera unit (up to 4 motor units),
         * so book in larger portions, and everything before a stop. */
        int stop = U8(STOP_REQ);
        if (stop || pending >= 12 || pending <= -12) {
            U32(ACCUM) += (uint32_t)pending;
            pending = 0;
            fw_pos_update();                         /* live position for the camera */
        }
        if (stop && fw_stop_abort(0, d))
            return;
    }

    if (rem) {                                       /* keep the sub-step, like stock */
        union dbl r;
        r.d = fw_i2d(rem);
        r.w[1] -= 8u << 20;
        *(volatile double *)0x20000020u = fw_dadd(*(volatile double *)0x20000020u, r.d);
    }
    /* coils off, as at the end of a stock move */
    fw_reg_write(0x24, (fw_reg_read(0x24) & 0xF800) | ((uint32_t)(last > 0) << 8));
    fw_reg_write(0x23, 0);
    fw_vd(1);
    fw_vd(0);
    fw_delay_us(1024);
}
