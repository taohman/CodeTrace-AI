import axios from "axios";

export interface OrderItemInput {
  sku: string;
  quantity: number;
  unitPrice: number;
}

export interface CreateOrderPayload {
  shippingAddress: string;
  paymentMethod: "CARD" | "COD";
  items: OrderItemInput[];
}

export interface OrderSummary {
  orderId: number;
  status: string;
  totalAmount: number;
  createdAt: string;
}

export async function submitOrder(payload: CreateOrderPayload): Promise<OrderSummary> {
  const response = await axios.post<OrderSummary>("/api/orders", payload);
  return response.data;
}

export async function fetchUserOrders(): Promise<OrderSummary[]> {
  const response = await axios.get<OrderSummary[]>("/api/orders");
  return response.data;
}
