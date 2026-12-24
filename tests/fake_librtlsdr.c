/* A fake librtlsdr for tests: the same C API, one or two "dongles" (FAKE_RTL_COUNT), an R820T tuner, and samples of a
   433.92 MHz carrier plus noise. Built by tests/test_rtlsdr.py with: cc -shared -fPIC -o libfakertlsdr.so fake_librtlsdr.c -lm */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <math.h>

typedef struct { uint32_t index, freq, rate; int gain, manual, open; double phase; } rtlsdr_dev_t;
static rtlsdr_dev_t devs[4];
static int count(void) { const char *c = getenv("FAKE_RTL_COUNT"); return c ? atoi(c) : 1; }
static const int gains[] = {0, 9, 14, 27, 37, 77, 87, 125, 144, 157, 166, 197, 207, 229, 254, 280, 297, 328, 338, 364, 372, 386, 402, 421, 434, 439, 445, 480, 496};

uint32_t rtlsdr_get_device_count(void) { return count(); }
const char *rtlsdr_get_device_name(uint32_t i) { return i < (uint32_t)count() ? "Generic RTL2832U OEM" : ""; }
int rtlsdr_get_device_usb_strings(uint32_t i, char *m, char *p, char *s) {
    if (i >= (uint32_t)count()) return -1;
    const char *v4 = getenv("FAKE_RTL_V4");               /* FAKE_RTL_V4=1: an RTL-SDR Blog V4 (R828D, HF from 500 kHz) */
    if (v4 && *v4 == '1') { strcpy(m, "RTLSDRBlog"); strcpy(p, "Blog V4"); } else { strcpy(m, "Realtek"); strcpy(p, "RTL2838UHIDIR"); }
    sprintf(s, "%08u", i + 1); return 0;
}
int rtlsdr_get_index_by_serial(const char *s) { int n = atoi(s); return (n >= 1 && n <= count()) ? n - 1 : -3; }
int rtlsdr_open(rtlsdr_dev_t **d, uint32_t i) {
    if (i >= (uint32_t)count() || devs[i].open) return -1;
    memset(&devs[i], 0, sizeof devs[i]); devs[i].index = i; devs[i].open = 1; devs[i].rate = 2048000; *d = &devs[i]; return 0;
}
int rtlsdr_close(rtlsdr_dev_t *d) { d->open = 0; return 0; }
static int is_v4(void) { const char *v = getenv("FAKE_RTL_V4"); return v && *v == '1'; }
int rtlsdr_set_center_freq(rtlsdr_dev_t *d, uint32_t f) { if (f < (is_v4() ? 500000u : 24000000u) || f > 1766000000) return -2; d->freq = f; return 0; }
uint32_t rtlsdr_get_center_freq(rtlsdr_dev_t *d) { return d->freq; }
int rtlsdr_set_sample_rate(rtlsdr_dev_t *d, uint32_t r) { d->rate = r; return 0; }
int rtlsdr_get_tuner_type(rtlsdr_dev_t *d) { (void)d; return is_v4() ? 6 : 5; }
int rtlsdr_get_tuner_gains(rtlsdr_dev_t *d, int *g) { (void)d; int n = sizeof gains / sizeof gains[0]; if (g) memcpy(g, gains, sizeof gains); return n; }
int rtlsdr_set_tuner_gain_mode(rtlsdr_dev_t *d, int manual) { d->manual = manual; return 0; }
int rtlsdr_set_tuner_gain(rtlsdr_dev_t *d, int g) { d->gain = g; return 0; }
int rtlsdr_set_agc_mode(rtlsdr_dev_t *d, int on) { (void)d; (void)on; return 0; }
int rtlsdr_set_freq_correction(rtlsdr_dev_t *d, int ppm) { (void)d; (void)ppm; return 0; }
int rtlsdr_reset_buffer(rtlsdr_dev_t *d) { (void)d; return 0; }
int rtlsdr_set_direct_sampling(rtlsdr_dev_t *d, int on) { (void)d; (void)on; return 0; }
int rtlsdr_set_bias_tee(rtlsdr_dev_t *d, int on) { (void)d; (void)on; return 0; }
int rtlsdr_read_sync(rtlsdr_dev_t *d, void *buf, int len, int *n_read) {
    uint8_t *b = buf; double off = 433.92e6 - (double)d->freq, w = 2 * M_PI * off / d->rate;
    int tone = fabs(off) < d->rate / 2.0;
    for (int k = 0; k + 1 < len; k += 2) {
        double i = ((rand() % 7) - 3), q = ((rand() % 7) - 3);
        if (tone) { i += 40 * cos(d->phase); q += 40 * sin(d->phase); d->phase += w; }
        b[k] = (uint8_t)(127.5 + i); b[k + 1] = (uint8_t)(127.5 + q);
    }
    *n_read = len; return 0;
}
