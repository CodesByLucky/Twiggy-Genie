export type Diet = 'veg' | 'nonveg' | 'jain' | 'eggetarian';

export interface ProfileInput {
  city: string | null;
  address: string | null;
  lat: number | null;
  lng: number | null;
  diet: Diet;
  allergens: string[];
  default_budget: number | null;
}

export interface Profile extends ProfileInput {
  id: string;
  email: string;
}

export interface AuthSession {
  access_token: string;
  profile: Profile;
}

export interface CartItem {
  dish_id: string;
  restaurant_id?: string | null;
  restaurant_name?: string | null;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
}

export interface Cart {
  restaurant_id: string | null;
  items: CartItem[];
  total: number;
}

export interface DeliveryEstimate {
  restaurant_id: string;
  restaurant_name: string;
  eta_minutes: number;
}

export interface Preview {
  deliveries?: DeliveryEstimate[];
  cart: Cart;
  eta_minutes: number;
  address: string;
  expires_at: string;
  requires_reconfirmation: boolean;
  approval_stage: 'initial' | 'reconfirm';
}

export type OrderStatus =
  'PLACED' | 'ACCEPTED' | 'PREPARING' | 'OUT_FOR_DELIVERY' | 'DELIVERED' | 'CANCELLED';

export interface Order {
  deliveries?: DeliveryEstimate[];
  order_id: string;
  status: OrderStatus;
  cart: Cart;
  address: string;
  eta_minutes: number;
  placed_at: string;
  cancelled_at: string | null;
}

export interface Suggestion {
  id: string;
  restaurant_id: string;
  restaurant_name: string;
  name: string;
  price: number;
  eta_minutes: number | null;
  spice_level: number;
  veg_type: 'veg' | 'egg' | 'nonveg';
  jain_friendly: boolean;
  allergens: string[];
}

export interface ToolTrace {
  tool: string;
  status: string;
  ms?: number;
}

export interface ChatReply {
  orders?: Order[];
  conversation_id: string;
  message: string;
  suggestions: Suggestion[];
  cart: Cart;
  preview: Preview | null;
  order: Order | null;
  trace: ToolTrace[];
  mode: 'gemini' | 'local';
}

export type ChatEntry =
  | { id: number; role: 'customer' | 'tracking'; text: string }
  | { id: number; role: 'genie'; reply: ChatReply };
