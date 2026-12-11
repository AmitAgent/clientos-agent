import {
  BarChart3,
  Bot,
  Building2,
  Handshake,
  LayoutDashboard,
  LifeBuoy,
  Megaphone,
  MessagesSquare,
  Settings,
  ShieldAlert,
  Sparkles,
  Star,
  Workflow,
  type LucideIcon,
} from "lucide-react";

export interface NavItem {
  title: string;
  href: string;
  icon: LucideIcon;
  description: string;
  /** Roadmap subphases that fill this page in. */
  arrivesIn: string;
}

// The 13 dashboard sections (docs/IMPLEMENTATION_ROADMAP.md, "Frontend navigation").
export const NAV_ITEMS: NavItem[] = [
  {
    title: "Overview",
    href: "/",
    icon: LayoutDashboard,
    description: "MVP metrics at a glance.",
    arrivesIn: "14A",
  },
  {
    title: "Organizations",
    href: "/organizations",
    icon: Building2,
    description: "Search, import and review organizations and contacts.",
    arrivesIn: "2C, 2D, 2J",
  },
  {
    title: "AI Software Builder",
    href: "/builder",
    icon: Sparkles,
    description: "Workflows, opportunities, blueprints and proposals.",
    arrivesIn: "6N, 6O",
  },
  {
    title: "Campaigns",
    href: "/campaigns",
    icon: Megaphone,
    description: "Create and monitor outreach campaigns.",
    arrivesIn: "8D, 8F",
  },
  {
    title: "Communications",
    href: "/communications",
    icon: MessagesSquare,
    description: "One inbox for every channel.",
    arrivesIn: "11G, 16F",
  },
  {
    title: "Leads & CRM",
    href: "/leads",
    icon: Handshake,
    description: "Pipeline board and table.",
    arrivesIn: "7C",
  },
  {
    title: "Human Intervention",
    href: "/intervention",
    icon: ShieldAlert,
    description: "Escalations that need the owner.",
    arrivesIn: "12F",
  },
  {
    title: "Clients & Reputation",
    href: "/clients",
    icon: Star,
    description: "Client profiles, feedback and testimonials.",
    arrivesIn: "18B, 18C",
  },
  {
    title: "Projects & Delivery",
    href: "/projects",
    icon: Workflow,
    description: "Projects and milestones.",
    arrivesIn: "18D",
  },
  {
    title: "Support & Maintenance",
    href: "/support",
    icon: LifeBuoy,
    description: "Tickets and renewals.",
    arrivesIn: "18F",
  },
  {
    title: "Analytics",
    href: "/analytics",
    icon: BarChart3,
    description: "Funnel, cost and system health.",
    arrivesIn: "19D, 19E",
  },
  {
    title: "Agent Management",
    href: "/agents",
    icon: Bot,
    description: "Knowledge, agent runs and agent controls.",
    arrivesIn: "5D, 13F, 14C",
  },
  {
    title: "Settings",
    href: "/settings",
    icon: Settings,
    description: "Integrations and access.",
    arrivesIn: "14B, 15A",
  },
];
