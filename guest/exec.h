#include <sys/types.h>
/* Runs one `flick exec` in its own process. `sock` leads to the client, and `server` is the server's first process. */
void exec_session(int sock, int server_pidfd) __attribute__((noreturn));

/* From init.c. Becomes the command that the server's request and then the exec request describe. */
void run_command(char *req, char *exec_req) __attribute__((noreturn));
extern char *server_request;
extern int complain, terminal;
