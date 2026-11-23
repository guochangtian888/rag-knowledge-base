import { createBrowserRouter } from 'react-router-dom'
import { BasicLayout } from '@/layouts/BasicLayout'
import { HomePage } from '@/pages/HomePage'
import { DocumentsPage } from '@/pages/DocumentsPage'
import { DocumentDetailPage } from '@/pages/DocumentDetailPage'
// 1. 新增：导入 ChatPage 组件
import { ChatPage } from '@/pages/ChatPage'

export const router = createBrowserRouter([
  {
    path: '/',
    element: <BasicLayout />,
    children: [
      { index: true, element: <HomePage /> },
      { path: 'documents', element: <DocumentsPage /> },
      { path: 'documents/:id', element: <DocumentDetailPage /> },
      // 2. 新增：配置 chat 路由
      { path: 'chat', element: <ChatPage /> },
    ],
  },
])