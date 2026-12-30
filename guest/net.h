#include <stdint.h>
/* `door` is where PID 1 receives a socket for each `flick exec`. */
struct net_link { volatile int used; int drain, drained, door; };
const char *net_start(uint8_t *out, uint8_t *in, struct net_link **link); /* answers what failed, or 0 */
int net_route(int add);
void net_drain(struct net_link *link);
