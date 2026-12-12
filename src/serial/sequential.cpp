#include "baseline_io.hpp"
#include <chrono>
int main(int argc,char** argv) { try {
 Problem p(argc,argv); auto a=std::move(p.input); auto b=a;
 const size_t sy=p.nx, sz=sy*p.ny;
 auto start=std::chrono::steady_clock::now();
 for(int t=0;t<p.steps;++t) {
  for(int z=1;z<p.nz-1;++z) for(int y=1;y<p.ny-1;++y) for(int x=1;x<p.nx-1;++x) {
   size_t i=size_t(z)*sz+size_t(y)*sy+x;
   b[i]=0.4f*a[i]+0.1f*(a[i-1]+a[i+1]+a[i-sy]+a[i+sy]+a[i-sz]+a[i+sz]);
  }
  a.swap(b);
 }
 auto end=std::chrono::steady_clock::now(); p.save(a);
 std::cout<<"TIME_MS="<<std::chrono::duration<double,std::milli>(end-start).count()<<'\n';
 } catch(const std::exception& e) { std::cerr<<e.what()<<'\n'; return 1; } }
