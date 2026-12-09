import { Layout, Menu } from 'antd'
import { DashboardOutlined, ExperimentOutlined, FileTextOutlined, MessageOutlined } from '@ant-design/icons'
import { Link, Outlet, useLocation } from 'react-router-dom'

const { Header, Sider, Content } = Layout

function resolveSelectedKey(pathname: string): string {
  if (pathname.startsWith('/documents')) return '/documents'
  if (pathname.startsWith('/chat')) return '/chat'
  if (pathname.startsWith('/evaluation')) return '/evaluation'
  return '/'
}

const menuItems = [
  { key: '/', icon: <DashboardOutlined />, label: <Link to="/">首页</Link> },
  {
    key: '/documents',
    icon: <FileTextOutlined />,
    label: <Link to="/documents">文档管理</Link>,
  },
  {
    key: '/chat',
    icon: <MessageOutlined />,
    label: <Link to="/chat">知识问答</Link>,
  },
  {
    key: '/evaluation',
    icon: <ExperimentOutlined />,
    label: <Link to="/evaluation">评测分析</Link>,
  },
]

export function BasicLayout() {
  const location = useLocation()
  // 3. 使用我们新增的辅助函数来计算当前选中的菜单项
  const selectedKey = resolveSelectedKey(location.pathname)

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Sider breakpoint="lg" collapsedWidth={64}>
        <div
          style={{
            color: '#fff',
            fontWeight: 600,
            textAlign: 'center',
            padding: '16px 0',
            fontSize: 16,
          }}
        >
          RAG 知识库
        </div>
        <Menu
          theme="dark"
          mode="inline"
          selectedKeys={[selectedKey]}
          items={menuItems}
        />
      </Sider>
      <Layout>
        <Header style={{ background: '#fff', paddingLeft: 24, fontSize: 16 }}>
          企业级 RAG 知识库
        </Header>
        <Content style={{ margin: 24 }}>
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  )
}