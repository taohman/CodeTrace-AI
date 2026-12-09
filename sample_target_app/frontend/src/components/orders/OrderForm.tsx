import React, { useState } from "react";
import { submitOrder, OrderItemInput } from "../../services/orderService";

interface OrderFormProps {
  cartItems: OrderItemInput[];
  onOrderCreated: (orderId: number) => void;
}

export function OrderForm({ cartItems, onOrderCreated }: OrderFormProps) {
  const [shippingAddress, setShippingAddress] = useState("");
  const [paymentMethod, setPaymentMethod] = useState<"CARD" | "COD">("CARD");
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  async function handleCreateOrder(e: React.FormEvent) {
    e.preventDefault();
    const created = await submitOrder({
      shippingAddress,
      paymentMethod,
      items: cartItems,
    });
    setStatusMsg(`Order #${created.orderId} confirmed (${created.status})`);
    onOrderCreated(created.orderId);
  }

  return (
    <form onSubmit={handleCreateOrder}>
      <h3>Checkout Order</h3>
      <textarea
        value={shippingAddress}
        onChange={(e) => setShippingAddress(e.target.value)}
        placeholder="Shipping address"
        required
      />
      <select value={paymentMethod} onChange={(e) => setPaymentMethod(e.target.value as "CARD" | "COD")}>
        <option value="CARD">Credit Card</option>
        <option value="COD">Cash on Delivery</option>
      </select>
      <button type="submit">Place Order</button>
      {statusMsg && <p>{statusMsg}</p>}
    </form>
  );
}
