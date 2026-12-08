#include <iostream>

static int available(int received, int sold) {
    return received - sold;
}

int main() {
    const int stock = available(42, 12);
    std::cout << "Units available: " << stock << std::endl;
    if (stock < 10) std::cout << "Reorder\n";
    else std::cout << "No reorder\n";
}
