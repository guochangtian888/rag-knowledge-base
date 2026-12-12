import { useEffect, useMemo, useRef, useState } from 'react'
import {
    Alert,
    Avatar,
    Button,
    Empty,
    Input,
    Layout,
    Space,
    Spin,
    Tag,
    Typography,
    message as antdMessage,
} from 'antd'
import { PlusOutlined, RobotOutlined, SendOutlined, UserOutlined, SafetyOutlined } from '@ant-design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { createConversation, getConversation } from '@/client/sdk.gen'
import type {
    AgentStep,
    CitationRead,
    MessageRead,
    QueryRouteRead,
    VerifyResultRead,
    ConversationListItem,
} from '@/client/types.gen'
import { streamChat, type ChatStreamEvent } from '@/api/chatStream'
import { conversationsQueryKey } from '@/api/queryKeys'
import { gfmComponents } from '@/components/markdownComponents'
import { AgentStepsPanel } from '@/components/AgentStepsPanel'
import { CitationList, type CitationListHandle } from '@/components/CitationList'
import { ConversationSidebar } from '@/components/ConversationSidebar'
import { QueryRoutePanel } from '@/components/QueryRoutePanel'
import { TraceIdPanel } from '@/components/TraceIdPanel'
import { formatApiError } from '@/utils/errors'
// 👇 引入用户 Store
import { useAuthStore } from '@/stores/authStore'

const { Title, Paragraph, Text } = Typography
const { TextArea } = Input
const { Sider, Content } = Layout

// 👇 修改：改成前缀
const STORAGE_KEY_PREFIX = 'rag.chat.conversation_id'
const REFUSAL_ANSWER = '抱歉，知识库中没有找到与该问题相关的可靠依据。'

type AssistantStatus = 'streaming' | 'verifying' | 'done' | 'error'

interface UiMessage {
    id: string
    role: 'user' | 'assistant'
    content: string
    citations: CitationRead[]
    queryRoute?: QueryRouteRead | null
    agentSteps?: AgentStep[] | null
    verifyResult?: VerifyResultRead | null
    traceId?: string | null
    traceUrl?: string | null
    refused?: boolean
    status?: AssistantStatus
    error?: string | null
}

function fromServerMessage(m: MessageRead): UiMessage {
    const isRefused = m.role === 'assistant' && (
        m.content.includes('知识库中没有找到与该问题相关的可靠依据') ||
        (m.verify_result && m.verify_result.verified === false)
    )

    return {
        id: m.id,
        role: m.role === 'assistant' ? 'assistant' : 'user',
        content: m.content,
        citations: m.citations ?? [],
        queryRoute: m.query_route ?? null,
        agentSteps: m.agent_steps ?? null,
        verifyResult: m.verify_result ?? null,
        traceId: (m as any).trace_id ?? null,
        traceUrl: (m as any).trace_url ?? null,
        refused: isRefused,
        status: 'done',
    }
}

export function ChatPage() {
    const queryClient = useQueryClient()

    // 👇 获取 userId 并定义 storageKey
    const userId = useAuthStore((s) => s.user?.id)
    const storageKey = `${STORAGE_KEY_PREFIX}.${userId}`

    // 👇 初始化时用 storageKey
    const [conversationId, setConversationId] = useState<string | null>(
        () => (userId ? localStorage.getItem(storageKey) : null),
    )
    const [draft, setDraft] = useState('')
    const [pendingMessages, setPendingMessages] = useState<UiMessage[]>([])
    const [isStreaming, setIsStreaming] = useState(false)
    const abortRef = useRef<AbortController | null>(null)
    const scrollRef = useRef<HTMLDivElement>(null)

    // 处理用户切换的情况（如果 userId 变化，重置 conversationId）
    useEffect(() => {
        const stored = userId ? localStorage.getItem(storageKey) : null
        setConversationId(stored)
    }, [userId, storageKey])

    // 创建会话
    const createMutation = useMutation({
        mutationFn: async () => {
            const res = await createConversation({ body: { title: '新对话' } })
            return res.data!
        },
        onSuccess: async (conversation) => {
            // 👇 替换 storageKey
            if (userId) localStorage.setItem(storageKey, conversation.id)
            setConversationId(conversation.id)
            setPendingMessages([])
            queryClient.removeQueries({ queryKey: ['conversation'] })
            await queryClient.invalidateQueries({ queryKey: conversationsQueryKey })
        },
    })

    // 没有 conversation_id 时自动创建一个
    useEffect(() => {
        if (!conversationId && !createMutation.isPending && userId) {
            createMutation.mutate()
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [conversationId, userId])

    // 拉取历史消息
    const historyQuery = useQuery({
        queryKey: ['conversation', conversationId],
        queryFn: async () => {
            const res = await getConversation({ path: { conversation_id: conversationId! } })
            return res.data!
        },
        enabled: Boolean(conversationId),
    })

    useEffect(() => {
        if (historyQuery.data) {
            setPendingMessages([])
        }
    }, [historyQuery.data])

    const allMessages = useMemo<UiMessage[]>(() => {
        const history = (historyQuery.data?.messages ?? []).map(fromServerMessage)
        return [...history, ...pendingMessages]
    }, [historyQuery.data, pendingMessages])

    useEffect(() => {
        scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' })
    }, [allMessages])

    useEffect(() => {
        return () => {
            abortRef.current?.abort()
        }
    }, [])

    const handleNewConversation = () => {
        abortRef.current?.abort()
        createMutation.mutate()
    }

    const handleSelectConversation = (id: string) => {
        if (id === conversationId) return
        abortRef.current?.abort()
        setPendingMessages([])
        setIsStreaming(false)
        // 👇 替换 storageKey
        if (userId) localStorage.setItem(storageKey, id)
        setConversationId(id)
    }

    const handleConversationDeleted = (deletedId: string) => {
        if (deletedId !== conversationId) return
        abortRef.current?.abort()
        setPendingMessages([])
        setIsStreaming(false)
        queryClient.removeQueries({ queryKey: ['conversation', deletedId] })

        const cachedData = queryClient.getQueryData<{ items: ConversationListItem[] }>(conversationsQueryKey)
        const remainingItems = cachedData?.items?.filter(item => item.id !== deletedId) || []

        if (remainingItems.length > 0) {
            const nextId = remainingItems[0].id
            // 👇 替换 storageKey
            if (userId) localStorage.setItem(storageKey, nextId)
            setConversationId(nextId)
        } else {
            // 👇 替换 storageKey
            if (userId) localStorage.removeItem(storageKey)
            setConversationId(null)
        }
    }

    const updateAssistant = (updater: (prev: UiMessage) => UiMessage) => {
        setPendingMessages((prev) => {
            if (prev.length === 0) return prev
            const lastIdx = prev.length - 1
            const last = prev[lastIdx]
            if (!last) return prev
            const next = prev.slice()
            next[lastIdx] = updater(last)
            return next
        })
    }

    const handleSend = async () => {
        const question = draft.trim()
        if (!question || !conversationId || isStreaming) return

        setDraft('')
        const userMsg: UiMessage = {
            id: `local-user-${Date.now()}`,
            role: 'user',
            content: question,
            citations: [],
            status: 'done',
        }
        const assistantMsg: UiMessage = {
            id: `local-assistant-${Date.now()}`,
            role: 'assistant',
            content: '',
            citations: [],
            status: 'streaming',
        }
        setPendingMessages((prev) => [...prev, userMsg, assistantMsg])
        setIsStreaming(true)

        const ctrl = new AbortController()
        abortRef.current = ctrl

        try {
            await streamChat({
                conversationId,
                question,
                signal: ctrl.signal,
                onEvent: (event: ChatStreamEvent) => {
                    switch (event.type) {
                        case 'start':
                            updateAssistant((prev) => ({
                                ...prev,
                                traceId: event.traceId,
                                traceUrl: event.traceUrl,
                            }))
                            break
                        case 'query_route':
                            updateAssistant((prev) => ({ ...prev, queryRoute: event.queryRoute }))
                            break
                        case 'agent_steps':
                            updateAssistant((prev) => ({ ...prev, agentSteps: event.steps }))
                            break
                        case 'citations':
                            updateAssistant((prev) => ({ ...prev, citations: event.citations }))
                            break
                        case 'token':
                            updateAssistant((prev) => ({
                                ...prev,
                                content: prev.content + event.delta,
                                status: 'streaming'
                            }))
                            break
                        case 'verify_result':
                            updateAssistant((prev) => {
                                const verifyResult: VerifyResultRead = {
                                    verified: event.verified,
                                    reason: event.reason,
                                }

                                if (!event.verified) {
                                    return {
                                        ...prev,
                                        content: event.replacementAnswer || REFUSAL_ANSWER,
                                        citations: [],
                                        refused: true,
                                        verifyResult,
                                        status: 'done',
                                    }
                                }
                                return { ...prev, verifyResult }
                            })
                            break
                        case 'end':
                            updateAssistant((prev) => ({
                                ...prev,
                                status: 'done',
                                refused: prev.refused || event.refused,
                            }))
                            break
                        case 'error':
                            updateAssistant((prev) => ({ ...prev, status: 'error', error: event.message }))
                            break
                    }
                },
            })
            await Promise.all([
                queryClient.invalidateQueries({ queryKey: ['conversation', conversationId] }),
                queryClient.invalidateQueries({ queryKey: conversationsQueryKey }),
            ])
        } catch (err) {
            const fallback = err instanceof Response ? await formatApiError(err) : (err as Error).message
            updateAssistant((prev) => ({
                ...prev,
                status: 'error',
                error: fallback || '请求失败',
            }))
            antdMessage.error(fallback || '问答请求失败')
        } finally {
            setIsStreaming(false)
            abortRef.current = null
        }
    }

    const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
        if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            handleSend()
        }
    }

    return (
        <Layout
            style={{
                height: 'calc(100vh - 112px)',
                background: '#fff',
                borderRadius: 8,
                overflow: 'hidden',
                border: '1px solid #f0f0f0',
            }}
        >
            <Sider
                width={260}
                theme="light"
                style={{ borderRight: '1px solid #f0f0f0', background: '#fafafa' }}
            >
                <ConversationSidebar
                    currentId={conversationId}
                    onSelect={handleSelectConversation}
                    onDeleted={handleConversationDeleted}
                    onCreateNew={handleNewConversation}
                    isCreating={createMutation.isPending}
                />
            </Sider>
            <Content style={{ display: 'flex', flexDirection: 'column' }}>
                <div ref={scrollRef} style={{ flex: 1, overflowY: 'auto', padding: 24 }}>
                    {historyQuery.isLoading ? (
                        <Spin />
                    ) : allMessages.length === 0 ? (
                        <Empty description="还没有问题，在下方输入开始提问" />
                    ) : (
                        allMessages.map((msg) => <MessageBubble key={msg.id} message={msg} />)
                    )}
                </div>
                <div
                    style={{
                        padding: 12,
                        borderTop: '1px solid #f0f0f0',
                        display: 'flex',
                        gap: 8,
                        background: '#fafafa',
                    }}
                >
                    <TextArea
                        value={draft}
                        onChange={(e) => setDraft(e.target.value)}
                        onKeyDown={handleKeyDown}
                        placeholder="输入你的问题，按 Enter 发送，Shift+Enter 换行"
                        autoSize={{ minRows: 2, maxRows: 6 }}
                        disabled={!conversationId || isStreaming}
                    />
                    <Button
                        type="primary"
                        icon={<SendOutlined />}
                        onClick={handleSend}
                        loading={isStreaming}
                        disabled={!conversationId || !draft.trim()}
                    >
                        发送
                    </Button>
                </div>
            </Content>
        </Layout>
    )
}

const CITATION_HASH_PREFIX = '#cite-'

function linkifyCitations(content: string, maxIndex: number, messageId: string): string {
    if (maxIndex <= 0) return content
    return content.replace(/\[(\d+)\]/g, (raw, num: string) => {
        const n = Number(num)
        if (n < 1 || n > maxIndex) return raw
        return `[[${n}]](${CITATION_HASH_PREFIX}${messageId}-${n})`
    })
}

function createMarkdownComponents(onCitationClick: (n: number) => void) {
    return {
        a: (props: React.ComponentProps<'a'>) => {
            const href = props.href ?? ''
            if (href.startsWith(CITATION_HASH_PREFIX)) {
                const n = Number(href.split('-').pop())
                return (
                    <a
                        {...props}
                        href={href}
                        onClick={(e) => {
                            e.preventDefault()
                            if (Number.isFinite(n)) onCitationClick(n)
                        }}
                    />
                )
            }
            return <a {...props} target="_blank" rel="noreferrer" />
        },
        ...gfmComponents,
    }
}

function AssistantHeader({ message }: { message: UiMessage }) {
    const isRefused = message.refused || (message.verifyResult && message.verifyResult.verified === false)

    if (isRefused) {
        return (
            <Alert
                type="warning"
                showIcon
                message="未在知识库中找到可靠依据"
                description={
                    message.verifyResult && message.verifyResult.verified === false
                        ? `答案校验未通过：${message.verifyResult.reason ?? '缺乏引用支撑'}，已替换为提示语`
                        : undefined
                }
                style={{ marginBottom: 8 }}
            />
        )
    }
    if (message.verifyResult?.verified === true) {
        return (
            <div style={{ marginBottom: 8 }}>
                <Tag color="green">已通过事实校验</Tag>
            </div>
        )
    }
    return null
}

interface MessageBubbleProps {
    message: UiMessage
}

function MessageBubble({ message }: MessageBubbleProps) {
    const isUser = message.role === 'user'
    const citationRef = useRef<CitationListHandle>(null)
    const components = useMemo(
        () => createMarkdownComponents((n) => citationRef.current?.expandAndScroll(n)),
        [],
    )
    const renderedContent = useMemo(
        () => linkifyCitations(message.content, message.citations.length, message.id),
        [message.content, message.citations.length, message.id],
    )

    const isStreamingState = message.status === 'streaming';
    const isHallucinationBlocked = message.refused;

    return (
        <div
            style={{
                display: 'flex',
                gap: 12,
                marginBottom: 24,
                flexDirection: isUser ? 'row-reverse' : 'row',
            }}
        >
            <Avatar
                icon={isUser ? <UserOutlined /> : <RobotOutlined />}
                style={{ background: isUser ? '#1677ff' : '#52c41a', flexShrink: 0 }}
            />
            <div
                style={{
                    maxWidth: '78%',
                    background: isUser ? '#e6f4ff' : '#f6f6f6',
                    padding: '12px 16px',
                    borderRadius: 8,
                    opacity: isStreamingState ? 0.85 : 1,
                    transition: 'opacity 0.3s ease'
                }}
            >
                {message.error ? (
                    <Alert type="error" message={message.error} style={{ marginBottom: 8 }} />
                ) : null}

                {!isUser ? <AssistantHeader message={message} /> : null}

                {message.content ? (
                    isUser ? (
                        <Text style={{ whiteSpace: 'pre-wrap' }}>{message.content}</Text>
                    ) : (
                        <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
                            {renderedContent}
                        </ReactMarkdown>
                    )
                ) : isStreamingState ? (
                    <Text type="secondary">
                        <Spin size="small" /> 正在思考并检索...
                    </Text>
                ) : null}

                {!isUser && isStreamingState && message.content && (
                    <div style={{ marginTop: 12, fontSize: 12, color: '#999', display: 'flex', alignItems: 'center', gap: 4 }}>
                        <SafetyOutlined spin /> 答案生成中，稍后将进行事实校验...
                    </div>
                )}

                {!isUser && message.traceId ? (
                    <TraceIdPanel traceId={message.traceId} traceUrl={message.traceUrl} />
                ) : null}

                {!isUser && message.queryRoute ? (
                    <QueryRoutePanel queryRoute={message.queryRoute} />
                ) : null}

                {!isUser && message.agentSteps && message.agentSteps.length > 0 ? (
                    <AgentStepsPanel steps={message.agentSteps} />
                ) : null}

                {!isUser && !isHallucinationBlocked && message.citations.length > 0 ? (
                    <CitationList ref={citationRef} citations={message.citations} messageId={message.id} />
                ) : null}
            </div>
        </div>
    )
}