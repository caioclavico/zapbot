#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <node_api.h>
#include <sys/socket.h>
#include <unistd.h>

static napi_value failure(napi_env env) {
 napi_throw_error(env, NULL, "scope-bridge-unavailable");
 return NULL;
}

static napi_value nonblocking(napi_env env, napi_callback_info info) {
 (void)info;
 int f=fcntl(3,F_GETFL);
 if(f<0||fcntl(3,F_SETFL,f|O_NONBLOCK)<0) return failure(env);
 napi_value out;
 if(napi_get_undefined(env,&out)!=napi_ok) return failure(env);
 return out;
}

static napi_value accept_one(napi_env env, napi_callback_info info) {
 (void)info;
 int fd;
 do { fd=accept4(3,NULL,NULL,SOCK_NONBLOCK|SOCK_CLOEXEC); } while(fd<0&&errno==EINTR);
 if(fd<0&&errno!=EAGAIN&&errno!=EWOULDBLOCK) return failure(env);
 napi_value out;
 if(napi_create_int32(env,fd,&out)!=napi_ok){
  if(fd>=0)close(fd);
  return failure(env);
 }
 return out;
}

NAPI_MODULE_INIT() {
 const napi_property_descriptor props[]={
  {.utf8name="prepare",.method=nonblocking,.attributes=napi_default},
  {.utf8name="acceptOne",.method=accept_one,.attributes=napi_default}
 };
 if(napi_define_properties(env,exports,2,props)!=napi_ok) return failure(env);
 return exports;
}
