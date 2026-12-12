#include "baseline_io.hpp"
#include <cuda_runtime.h>
#include <chrono>
#include <algorithm>
static void check(cudaError_t e) { if(e!=cudaSuccess) throw std::runtime_error(cudaGetErrorString(e)); }
struct DeviceBuffer { float* ptr=nullptr; explicit DeviceBuffer(size_t n){check(cudaMalloc(reinterpret_cast<void**>(&ptr),n*sizeof(float)));} ~DeviceBuffer(){cudaFree(ptr);} DeviceBuffer(const DeviceBuffer&)=delete; };
__global__ void stencil(const float* a,float* b,int nx,int ny,int nz,size_t n) {
 size_t sy=nx,sz=sy*ny;
 for(size_t i=size_t(blockIdx.x)*blockDim.x+threadIdx.x;i<n;i+=size_t(gridDim.x)*blockDim.x) {
  int x=i%nx,y=(i/sy)%ny,z=i/sz;
  if(x==0||x==nx-1||y==0||y==ny-1||z==0||z==nz-1) continue;
  b[i]=0.4f*a[i]+0.1f*(a[i-1]+a[i+1]+a[i-sy]+a[i+sy]+a[i-sz]+a[i+sz]);
 }
}
int main(int argc,char** argv) { try {
 Problem p(argc,argv); DeviceBuffer da(p.n),db(p.n); size_t bytes=p.n*sizeof(float);
 check(cudaMemcpy(da.ptr,p.input.data(),bytes,cudaMemcpyHostToDevice));
 check(cudaMemcpy(db.ptr,da.ptr,bytes,cudaMemcpyDeviceToDevice));
 float *a=da.ptr,*b=db.ptr; constexpr int threads=256;
 int blocks=int(std::min<size_t>((p.n+threads-1)/threads,65535));
 check(cudaDeviceSynchronize()); auto start=std::chrono::steady_clock::now();
 for(int t=0;t<p.steps;++t) { stencil<<<blocks,threads>>>(a,b,p.nx,p.ny,p.nz,p.n); check(cudaGetLastError()); std::swap(a,b); }
 check(cudaDeviceSynchronize()); auto end=std::chrono::steady_clock::now();
 check(cudaMemcpy(p.input.data(),a,bytes,cudaMemcpyDeviceToHost)); p.save(p.input);
 std::cout<<"TIME_MS="<<std::chrono::duration<double,std::milli>(end-start).count()<<'\n';
 } catch(const std::exception& e) { std::cerr<<e.what()<<'\n'; return 1; } }
