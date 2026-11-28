# 自定义PostgreSQL镜像：pgvector+zhparser（中文全文检索）
# 社区没有同时维护pgvector+zhparser的官方镜像，所以用多阶段构建：
# -build阶段在postgres:16-bookworm上编译 scws与zhparser
# -运行阶段直接基于 pgvector/pgvector：pg16把zhparser产物拷过

# ==========================================
# 阶段 1：Builder 阶段（负责编译工作）
# ==========================================
ARG PG_MAJOR=16
FROM postgres:${PG_MAJOR}-bookworm AS builder

ARG PG_MAJOR
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       build-essential \
       ca-certificates \
       curl \
       git \
       postgresql-server-dev-${PG_MAJOR} \
    && rm -rf /var/lib/apt/lists/*

# 1. 编译 SCWS（zhparser 的底层中文分词库）
RUN curl -fsSL http://www.xunsearch.com/scws/down/scws-1.2.3.tar.bz2 -o /tmp/scws.tar.bz2 \
    && mkdir -p /tmp/scws \
    && tar -xjf /tmp/scws.tar.bz2 -C /tmp/scws --strip-components=1 \
    && cd /tmp/scws \
    && ./configure \
    && make -j"$(nproc)" \
    && make install

# 2. 编译 zhparser 本体
RUN git clone --depth 1 https://github.com/amutu/zhparser.git /tmp/zhparser \
    && cd /tmp/zhparser \
    && make \
    && make install


# ==========================================
# 阶段 2：运行阶段（最终生成的镜像）
# ==========================================
FROM pgvector/pgvector:pg16

ARG PG_MAJOR=16

# 从 builder 阶段拷贝编译好的产物到当前运行环境
COPY --from=builder /usr/lib/postgresql/${PG_MAJOR}/lib/zhparser.so /usr/lib/postgresql/${PG_MAJOR}/lib/
COPY --from=builder /usr/local/lib/libscws.* /usr/local/lib/
COPY --from=builder /usr/share/postgresql/${PG_MAJOR}/extension/zhparser* /usr/share/postgresql/${PG_MAJOR}/extension/
COPY --from=builder /usr/share/postgresql/${PG_MAJOR}/tsearch_data/ /usr/share/postgresql/${PG_MAJOR}/tsearch_data/

# 刷新动态链接器缓存，让 PG 能找到 libscws.so
RUN ldconfig