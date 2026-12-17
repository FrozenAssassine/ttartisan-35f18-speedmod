/* firmware routines used by speedmod.c (fw 1.01, app base 0x08004000) */
fw_reg_read   = 0x0800d4e9;
fw_reg_write  = 0x0800d559;
fw_vd         = 0x0800ae39;
fw_delay_us   = 0x0800e0d1;
fw_conv       = 0x08004929;
fw_d2iz       = 0x0800f511;
fw_i2d        = 0x0800f5cb;
fw_dadd       = 0x0800f071;
fw_stop_abort = 0x080042a5;
fw_pos_update = 0x0800d599;
fw_gpio_write = 0x0800a8b7;
fw_motor      = 0x0800b0ad;

SECTIONS {
  .text 0x08018980 : { *(.text.entry) *(.text*) *(.rodata*) }
  /DISCARD/ : { *(.ARM.exidx*) *(.comment) *(.ARM.attributes) }
}
