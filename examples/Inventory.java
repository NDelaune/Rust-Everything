public class Inventory {
    static int available(int received, int sold) {
        return received - sold;
    }

    public static void main(String[] args) {
        int stock = available(42, 12);
        System.out.println("Units available:");
        System.out.println(stock);
        System.out.println("Reorder?");
        System.out.println(stock < 10);
    }
}
