/*
 * sys.h - what Main.c (the tasks) and shell.c (the commands) share
 *
 * Everything here is owned by Main.c.  The shell only READS the counters
 * and only REQUESTS changes (prof_request_clear, the fault masks) - one
 * writer per variable, the rule this whole template is built on.  Two
 * exceptions, both on purpose: tel_quiet has the shell as its ONLY writer,
 * and the app's state has two (the app task steps it; the shell's keys and
 * lobby commands change it), so both hold app_lock.
 */
#ifndef SYS_H
#define SYS_H

#include <stddef.h>
#include <stdint.h>
#include "os.h"
#include "health.h"
#include "prof.h"

/* The watched tasks.  Index = health counter = prof[] slot = fault-mask bit. */
enum { T_INPUT = 0, T_APP, T_DISPLAY, T_TEL, T_WATCHED };

extern os_mutex_t print_lock;    /* whole lines on the serial port          */
extern os_mutex_t bus_lock;      /* I2C1: the OLED, and anything you add    */
extern os_mutex_t app_lock;      /* the app's state: step, shell, draw, tel */

extern health_t   health;
extern prof_t     prof[T_WATCHED];

extern volatile uint32_t fault_hang;   /* bit i: task i blocks forever       */
extern volatile uint32_t fault_spin;   /* bit i: task i spins forever        */
extern volatile uint32_t i2c_errors;
extern uint8_t           oled_ok;      /* written once, before os_start()    */
extern uint32_t          boot_flags;   /* RCC->CSR2 as found at reset        */
extern volatile uint8_t  tel_quiet;    /* `quiet`/`loud`: only the shell writes */
extern volatile uint32_t shell_lines;  /* lines the shell has handled ($ASY); only the shell writes */

#define SAY_MAX 160                            /* one say() line, at most (on the caller's stack) */
void say(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
void say_text(const char *text);               /* a fixed text of any length, as is */
void send_body(const char *body, int len);     /* $BODY*CS\n */
extern volatile uint32_t oled_redraws;         /* display: redraws since the last `stats` (R2) */
void board_reset(void);                        /* NVIC_SystemReset(), from a task (Main.c) */

void task_shell(void *arg);                    /* shell.c */

#endif
