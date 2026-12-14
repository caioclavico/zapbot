#define _GNU_SOURCE
#include <sys/socket.h>
#include <sys/statvfs.h>
#include <sys/un.h>
#include <string.h>
#include <stddef.h>

int main(int argc,char **argv) {
 if(argc!=2||argv[1][0]!='/') return 1;
 struct sockaddr_un address={0};
 socklen_t n=sizeof(address), l=sizeof(int);
 int accepting=0,type=0;
 struct statvfs m;
 if(getsockname(3,(struct sockaddr *)&address,&n)||address.sun_family!=AF_UNIX||
    n<=offsetof(struct sockaddr_un,sun_path)||n>sizeof(address)||
    !memchr(address.sun_path,0,n - offsetof(struct sockaddr_un,sun_path))||
    strcmp(address.sun_path,argv[1])) return 2;
 if(getsockopt(3,SOL_SOCKET,SO_TYPE,&type,&l)||type!=SOCK_STREAM) return 3;
 l=sizeof(int);
 if(getsockopt(3,SOL_SOCKET,SO_ACCEPTCONN,&accepting,&l)||accepting!=1) return 4;
 if(statvfs(argv[1],&m)||!(m.f_flag&ST_RDONLY)) return 5;
 return 0;
}
