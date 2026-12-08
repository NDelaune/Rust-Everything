function available(received: number, sold: number): number {
    return received - sold;
}

const deliveries: number[] = [42, 18, 30];
const stock: number = available(deliveries[0], 12);
const reorder: boolean = stock < 10;
console.log("Units available:");
console.log(stock);
console.log("Reorder?");
console.log(reorder);
