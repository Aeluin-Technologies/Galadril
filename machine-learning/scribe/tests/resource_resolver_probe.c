/* Exercise the shared resolver wire under the native plugin launcher. */
#include <poll.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

static int read_frame(char *frame, size_t capacity) {
  for (size_t size = 0; size + 1 < capacity; ++size) {
    const ssize_t count = read(STDIN_FILENO, frame + size, 1);
    if (count != 1) {
      return count == 0 && size == 0 ? 0 : -1;
    }
    if (frame[size] == '\n') {
      frame[size + 1] = '\0';
      return 1;
    }
  }
  return -1;
}

int main(void) {
  char frame[24 * 1024 + 2];
  int status;
  while ((status = read_frame(frame, sizeof frame)) > 0) {
    const char prefix[] = "{\"version\":1,\"id\":";
    if (strncmp(frame, prefix, sizeof prefix - 1) != 0) {
      return 1;
    }
    const char id = frame[sizeof prefix - 1];
    if (id < '1' || id > '4' || frame[sizeof prefix] != ',') {
      return 1;
    }

    const char *outcome = "{\"type\":\"ack\"}";
    if (strstr(frame, "\"type\":\"execute\"") != NULL) {
      if (strstr(frame,
                 "\"data\":{\"query\":\"hold\",\"aliases\":[\"one\",\"two\"]}") != NULL) {
        /* Leave a partial response while waiting for the host to cancel. */
        if (write(STDOUT_FILENO, "{", 1) != 1) {
          return 1;
        }
        /* Input can already be buffered as a complete sealed transcript. */
        return poll(NULL, 0, 10000) == 0 ? 0 : 1;
      }
      if (strstr(frame,
                 "\"data\":{\"query\":\"invalid\",\"aliases\":[\"one\",\"two\"]}") != NULL) {
        outcome = "{\"type\":\"result\",\"output\":{\"authorized\":true}}";
      } else if (strstr(frame,
                        "\"data\":{\"query\":\"two\",\"aliases\":[\"one\",\"two\"]}") != NULL) {
        outcome = "{\"type\":\"result\",\"output\":{\"type\":\"completed\","
                  "\"output\":{\"proposal\":{\"aliases\":[\"two\"]}}}}";
      } else {
        return 1;
      }
    }
    char response[512];
    int length = snprintf(response, sizeof response,
                          "{\"version\":1,\"id\":%c,\"outcome\":%s}\n", id,
                          outcome);
    if (length <= 0 || (size_t)length >= sizeof response ||
        write(STDOUT_FILENO, response, (size_t)length) != length) {
      return 1;
    }
  }
  return status < 0 ? 1 : 0;
}
