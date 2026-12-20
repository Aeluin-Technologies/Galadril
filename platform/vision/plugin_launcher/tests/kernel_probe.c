/* A static, stdio-only payload for the isolated Linux launcher tests. */

#include <errno.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

int main(int argc, char **argv) {
  if (argc < 2) {
    return EXIT_FAILURE;
  }
  if (strcmp(argv[1], "hold") == 0) {
    char input[512];
    char output[64];
    int length = snprintf(output, sizeof(output), "%ld\n", (long)getpid());
    if (getenv("GALADRIL_TEST_CREDENTIAL") != NULL || length <= 0 ||
        length >= sizeof(output) ||
        write(STDOUT_FILENO, output, length) != length) {
      return EXIT_FAILURE;
    }
    ssize_t count;
    do {
      count = read(STDIN_FILENO, input, sizeof(input));
      if (count > 0 && input[0] == '!') {
        if (poll(NULL, 0, 8000) != 0) {
          return EXIT_FAILURE;
        }
      }
    } while (count > 0);
    return count == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
  }
  const char reached[] = "reached\n";
  if (write(STDOUT_FILENO, reached, sizeof(reached) - 1) != sizeof(reached) - 1) {
    return EXIT_FAILURE;
  }
  if (strcmp(argv[1], "file") == 0 && argc == 3) {
    FILE *file = fopen(argv[2], "r");
    if (file != NULL) {
      fclose(file);
      return EXIT_FAILURE;
    }
    return errno == EPERM ? EXIT_SUCCESS : EXIT_FAILURE;
  }
  if (strcmp(argv[1], "socket") == 0) {
    int descriptor = socket(AF_INET, SOCK_DGRAM, 0);
    if (descriptor >= 0) {
      close(descriptor);
      return EXIT_FAILURE;
    }
    return errno == EPERM ? EXIT_SUCCESS : EXIT_FAILURE;
  }
  if (strcmp(argv[1], "child") == 0) {
    pid_t child = fork();
    if (child == 0) {
      _exit(EXIT_SUCCESS);
    }
    if (child >= 0) {
      return EXIT_FAILURE;
    }
    return errno == EPERM ? EXIT_SUCCESS : EXIT_FAILURE;
  }
  return EXIT_FAILURE;
}
