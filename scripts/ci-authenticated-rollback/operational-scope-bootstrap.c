#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stddef.h>
#include <string.h>
#include <stdio.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

static const char broker[]="/run/odisseu-release-scope-reader/handoff.sock";
static const char target[]="/run/odisseu-release-scope-reader/announcement-scope.sock";

static int fd_from_broker(void) {
 int s=socket(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0);
 struct sockaddr_un a={.sun_family=AF_UNIX};
 memcpy(a.sun_path,broker,sizeof broker);
 if(s<0||connect(s,(struct sockaddr*)&a,sizeof a)) return -1;
 struct ucred peer;
 socklen_t len=sizeof peer;
 if(getsockopt(s,SOL_SOCKET,SO_PEERCRED,&peer,&len)||len!=sizeof peer||peer.uid!=0||peer.gid!=0)
  return -1;
 if(send(s,"S",1,MSG_NOSIGNAL)!=1) return -1;
 struct pollfd p={.fd=s,.events=POLLIN};
 if(poll(&p,1,30000)!=1) {
  fputs("scope-bootstrap: descriptor-wait-expired\n",stderr);
  return -1;
 }
 char frame=0;
 struct iovec vec={.iov_base=&frame,.iov_len=1};
 union{struct cmsghdr align;char bytes[CMSG_SPACE(sizeof(int))];} control;
 struct msghdr msg={.msg_iov=&vec,.msg_iovlen=1,.msg_control=control.bytes,.msg_controllen=sizeof control.bytes};
 if(recvmsg(s,&msg,MSG_CMSG_CLOEXEC)!=1||frame!='L'||msg.msg_flags&(MSG_TRUNC|MSG_CTRUNC))return -1;
 struct cmsghdr *h=CMSG_FIRSTHDR(&msg);
 if(!h||h->cmsg_level!=SOL_SOCKET||h->cmsg_type!=SCM_RIGHTS||h->cmsg_len!=CMSG_LEN(sizeof(int))||CMSG_NXTHDR(&msg,h))return -1;
 int fd=-1;
 memcpy(&fd,CMSG_DATA(h),sizeof fd);
 struct sockaddr_un bound={0};
 len=sizeof bound;
 if(getsockname(fd,(struct sockaddr*)&bound,&len)||bound.sun_family!=AF_UNIX||len!=offsetof(struct sockaddr_un,sun_path)+sizeof target||memcmp(bound.sun_path,target,sizeof target))
  return -1;
 close(s);
 if(fd!=3){if(dup2(fd,3)!=3)return -1;close(fd);}
 if(fcntl(3,F_SETFD,0))return -1;
 return 3;
}

int main(void) {
 if(geteuid()!=1000||getegid()!=1000||fd_from_broker()!=3)return 43;
 fputs("scope-bootstrap: descriptor-authenticated\n",stderr);
 execl("/usr/local/bin/node","node","/app/target/main.js",(char*)0);
 return 44;
}
