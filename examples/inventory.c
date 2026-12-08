#include <stdio.h>

static int available(int received, int sold) {
    return received - sold;
}

int main(void) {
    const int stock = available(42, 12);
    printf("Units available: %d\n", stock);
    if (stock < 10) puts("Reorder");
    else puts("No reorder");
    return 0;
}
