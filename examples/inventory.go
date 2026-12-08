package main

import "fmt"

func available(received int, sold int) int {
	return received - sold
}

func main() {
	stock := available(42, 12)
	fmt.Println("Units available:", stock)
	fmt.Println("Reorder?", stock < 10)
}
