// _sandbox: switch the gpibhelper process into seccomp strict mode (GPIB-Remote device helpers;
// server/gpibremote/helper_runner.py calls enter() before it reads any helper code).
// After enter() only read(), write(), exit() and sigreturn() are allowed;
// any other system call kills the process with SIGKILL.
#include <errno.h>
#include <unistd.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <linux/seccomp.h>
#include "py/runtime.h"

static int sandbox_active = 0;

static mp_obj_t sandbox_enter(void) {
    if (prctl(PR_SET_SECCOMP, SECCOMP_MODE_STRICT, 0, 0, 0) != 0) {
        mp_raise_OSError(errno);
    }
    sandbox_active = 1;
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_0(sandbox_enter_obj, sandbox_enter);

static mp_obj_t sandbox_active_fn(void) {
    return mp_obj_new_bool(sandbox_active);
}
static MP_DEFINE_CONST_FUN_OBJ_0(sandbox_active_obj, sandbox_active_fn);

// exit_group() is not allowed in strict mode, so leave with the plain exit() call.
static mp_obj_t sandbox_exit(mp_obj_t code) {
    syscall(SYS_exit, (int)mp_obj_get_int(code));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(sandbox_exit_obj, sandbox_exit);

static const mp_rom_map_elem_t sandbox_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR__sandbox) },
    { MP_ROM_QSTR(MP_QSTR_enter), MP_ROM_PTR(&sandbox_enter_obj) },
    { MP_ROM_QSTR(MP_QSTR_active), MP_ROM_PTR(&sandbox_active_obj) },
    { MP_ROM_QSTR(MP_QSTR_exit), MP_ROM_PTR(&sandbox_exit_obj) },
};
static MP_DEFINE_CONST_DICT(sandbox_globals, sandbox_globals_table);

const mp_obj_module_t sandbox_user_cmodule = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&sandbox_globals,
};
MP_REGISTER_MODULE(MP_QSTR__sandbox, sandbox_user_cmodule);
