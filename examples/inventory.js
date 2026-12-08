"use strict";

function available(received, sold) {
    return received - sold;
}

const stock = available(42, 12);
console.log("Units available:");
console.log(stock);
console.log("Reorder?");
console.log(stock < 10);
