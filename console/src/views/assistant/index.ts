// The owner's assistant panel (docs/control-api.md, "The owner's assistant"). The layout places the button and the dock.
//   panel.tsx         the dock: open/close (⌘J), width, header, settings menu
//   disclosure.tsx    what it sends where, before it can be switched on
//   conversation.tsx  one conversation: turns, what each read, cost, proposals, the composer
//   chats.tsx         the list of conversations
//   page.ts           the identity of the page the owner has open (memoryd builds the context)
//   answer.tsx        an answer's text, with links that open console screens
//   store.ts          open, width and current conversation
export { AssistantButton, AssistantDock } from "./panel"
